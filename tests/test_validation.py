import os
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from lxml import etree

from django_xrechnung.artifacts import read_artifact
from django_xrechnung.config import config
from django_xrechnung.services import finalize_invoice
from django_xrechnung.validation import (
    ValidatorUnavailable,
    assess_report,
    validate_xml,
)
from tests.validation_helpers import fake_kosit_home

ACCEPTED = b'<rep:report xmlns:rep="http://www.xoev.de/de/validator/varl/1"><rep:assessment><rep:accept/></rep:assessment></rep:report>'


def test_report_requires_acceptance_and_successful_exit():
    assert assess_report(ACCEPTED, 0) == ACCEPTED.decode()
    with pytest.raises(ValidatorUnavailable):
        assess_report(ACCEPTED, 1)
    with pytest.raises(ValidationError):
        assess_report(ACCEPTED.replace(b"accept", b"reject"), 0)
    with pytest.raises(ValidatorUnavailable):
        assess_report(b"not XML", 0)
    with pytest.raises(ValidationError):
        assess_report(b"<Invoice/>", 0)


def test_report_error_ids_surface():
    report = ACCEPTED.replace(
        b"</rep:report>",
        b'<svrl:failed-assert xmlns:svrl="http://purl.oclc.org/dsdl/svrl" id="BR-CO-10" flag="fatal"><svrl:text>Totals disagree</svrl:text></svrl:failed-assert></rep:report>',
    )
    with pytest.raises(ValidationError, match="BR-CO-10: Totals disagree"):
        assess_report(report, 0)


def test_missing_validator_fails_closed(settings):
    settings.DJANGO_XRECHNUNG = {}
    with pytest.raises(ValidatorUnavailable, match="KOSIT_HOME"):
        validate_xml(
            (Path(__file__).parent / "fixtures/valid_invoice.xml").read_bytes()
        )


def test_missing_report_and_timeout_fail_closed(monkeypatch, settings, tmp_path):
    """A missing report file and a timeout are properties of the spawned process.

    KOSIT_URL is cleared explicitly: with a daemon there is no report file and no
    subprocess to time out, so this exercises the command-line transport.
    """
    import json

    from django_xrechnung.inbound_processing import ProcessingFailure
    from django_xrechnung.inbound_profiles import XRECHNUNG_PROFILE

    settings.DJANGO_XRECHNUNG = {**settings.DJANGO_XRECHNUNG, "KOSIT_URL": ""}
    (tmp_path / "manifest.json").write_text("{}")
    monkeypatch.setattr(
        "django_xrechnung.inbound_processing.validator_home",
        lambda **kwargs: fake_kosit_home(tmp_path),
    )
    outputs = iter(
        [
            (
                0,
                json.dumps(
                    {
                        "syntax": "ubl_invoice",
                        "profile": XRECHNUNG_PROFILE,
                        "detected_media_type": "application/xml",
                    }
                ).encode(),
                b"",
            ),
            (0, b"", b""),
        ]
    )
    monkeypatch.setattr(
        "django_xrechnung.inbound_processing.run_bounded",
        lambda *args, **kwargs: next(outputs),
    )
    with pytest.raises(ValidatorUnavailable, match="no report"):
        validate_xml(b"<Invoice/>")

    def timed_out(*args, **kwargs):
        raise ProcessingFailure("Processing exceeded the configured time limit.")

    monkeypatch.setattr("django_xrechnung.inbound_processing.run_bounded", timed_out)
    with pytest.raises(ValidatorUnavailable, match="time limit"):
        validate_xml(b"<Invoice/>")


def test_settings_override_pyproject_and_changes_take_effect(settings, tmp_path):
    settings.BASE_DIR = tmp_path
    (tmp_path / "pyproject.toml").write_text(
        "[tool.django-xrechnung]\nPAGINATION_SIZE = 7\n"
    )
    settings.DJANGO_XRECHNUNG = {}
    assert config.get("PAGINATION_SIZE") == 7
    settings.DJANGO_XRECHNUNG = {"PAGINATION_SIZE": 3}
    assert config.get("PAGINATION_SIZE") == 3
    settings.DJANGO_XRECHNUNG = {"XML_VALIDATION": False}
    with pytest.raises(ImproperlyConfigured, match="mandatory"):
        config.get("PAGINATION_SIZE")


def test_a_project_without_a_pyproject_falls_back_to_the_defaults(settings, tmp_path):
    settings.BASE_DIR = tmp_path
    settings.DJANGO_XRECHNUNG = {}
    assert config.get("PAGINATION_SIZE") == 20
    assert config.get("KOSIT_HOME") == ""


def test_an_unparsable_pyproject_is_reported_not_ignored(settings, tmp_path):
    """Silently falling back would run with settings nobody wrote."""
    settings.BASE_DIR = tmp_path
    (tmp_path / "pyproject.toml").write_text("[tool.django-xrechnung\nbroken")
    settings.DJANGO_XRECHNUNG = {}
    with pytest.raises(ImproperlyConfigured, match="Cannot read XRechnung config"):
        config.get("PAGINATION_SIZE")


def test_an_unreadable_pyproject_is_reported_not_ignored(settings, tmp_path):
    settings.BASE_DIR = tmp_path
    target = tmp_path / "pyproject.toml"
    target.write_text("[tool.django-xrechnung]\nPAGINATION_SIZE = 7\n")
    target.chmod(0o000)
    settings.DJANGO_XRECHNUNG = {}
    try:
        if os.access(target, os.R_OK):  # running as root; the mode is not enforced
            pytest.skip("file permissions are not enforced for this user")
        with pytest.raises(ImproperlyConfigured, match="Cannot read XRechnung config"):
            config.get("PAGINATION_SIZE")
    finally:
        target.chmod(0o600)


@pytest.mark.kosit
@pytest.mark.django_db
def test_official_validator_accepts_generated_invoice(invoice):
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert "accept" in read_artifact(finished.validation_report).decode()
    assert finished.pdf_content.startswith(b"%PDF-")


@pytest.mark.kosit
@pytest.mark.django_db
def test_official_validator_accepts_reduced_rate_and_payment_terms(invoice):
    line = invoice.line_items.get()
    line.tax_rate = 7
    line.unit_price = "0.025"
    line.quantity = 1
    line.save()
    invoice.refresh_from_db()
    invoice.due_date = None
    invoice.payment_terms = "Zahlbar innerhalb von 30 Tagen."
    invoice.supplier_vat_id = ""
    invoice.supplier_tax_id = "12/345/67890"
    invoice.supplier_identifier = "SELLER-123"
    invoice.save()
    finished = finalize_invoice(invoice)
    assert finished.total_amount == line.line_total
    assert finished.tax_amount == 0


@pytest.mark.kosit
@pytest.mark.parametrize("mutation", ["total", "missing_reference", "schema"])
def test_official_validator_rejects_invalid_documents(mutation):
    root = etree.parse(str(Path(__file__).parent / "fixtures" / "valid_invoice.xml"))
    namespaces = {
        "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
        "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    }
    if mutation == "total":
        root.find(
            "cac:LegalMonetaryTotal/cbc:PayableAmount", namespaces
        ).text = "999.00"
    elif mutation == "missing_reference":
        node = root.find("cbc:BuyerReference", namespaces)
        node.getparent().remove(node)
    else:
        etree.SubElement(root.getroot(), "Unexpected")
    with pytest.raises(ValidationError):
        validate_xml(etree.tostring(root))


def test_kosit_report_messages_include_rule_ids():
    report = ACCEPTED.replace(b"accept", b"reject").replace(
        b"</rep:report>",
        b'<rep:message level="error" code="BR-CO-26">Seller identification is missing.</rep:message></rep:report>',
    )
    with pytest.raises(
        ValidationError, match="BR-CO-26: Seller identification is missing"
    ):
        assess_report(report, 1)


@pytest.mark.parametrize(
    "supplied", [{"invalid": 1}, [], {"input_bytes": True}, {"seconds": 0}]
)
def test_output_limits_reject_invalid_configuration(supplied):
    from django_xrechnung.validation import validate_document

    # Operator error, not an invoice outcome: never a rejected/unavailable result.
    with pytest.raises(ImproperlyConfigured):
        validate_document(b"<x/>", settings={"VALIDATION_LIMITS": supplied})


def test_output_limit_and_empty_acceptance_are_not_valid():
    from django_xrechnung.inbound_processing import ReceiptResult
    from django_xrechnung.validation import require_accepted, validate_document

    result = validate_document(
        b"<x/>", settings={"VALIDATION_LIMITS": {"input_bytes": 1}}
    )
    with pytest.raises(ValidationError, match="byte limit"):
        require_accepted(result)
    with pytest.raises(ValidationError):
        require_accepted(ReceiptResult(validation_state="accepted"))


@pytest.mark.parametrize(
    "supplied",
    [
        {"VALIDATOR_TIMEOUT": "60"},
        {"VALIDATOR_TIMEOUT": 0},
        {"VALIDATION_LIMITS": {"unknown": 1}},
        {"VALIDATION_LIMITS": {"seconds": True}},
        {"INBOUND_LIMITS": {"seconds": 0}},
        {"SELLER_DEFAULTS": {"not_a_field": "x"}},
        {"CURRENCY": "EUR"},
    ],
)
def test_misconfiguration_is_reported_by_system_checks(settings, supplied):
    from django.core.checks import registry

    from django_xrechnung.checks import check_configuration

    # Called directly: run_checks() would also run Django's model checks, which open
    # a database connection the check itself never needs.
    assert check_configuration in registry.registry.get_checks()
    settings.DJANGO_XRECHNUNG = supplied
    messages = check_configuration(app_configs=None)
    assert messages and all(m.id.startswith("django_xrechnung.E") for m in messages)


def test_configuration_checks_pass_for_the_test_settings():
    from django_xrechnung.checks import check_configuration

    assert check_configuration(app_configs=None) == []


@pytest.mark.django_db
def test_misconfigured_limits_do_not_reach_the_invoice_as_a_result(invoice, settings):
    # A bad setting must not be reported as rejection, and must not escape as a
    # bare ValueError that views and the admin action do not handle.
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": "", "VALIDATOR_TIMEOUT": "60"}
    with pytest.raises(ImproperlyConfigured):
        finalize_invoice(invoice)
    invoice.refresh_from_db()
    assert invoice.status == "draft"
    assert not invoice.validation_report
