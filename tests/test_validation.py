import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from lxml import etree

from django_xrechnung.config import config
from django_xrechnung.services import finalize_invoice
from django_xrechnung.validation import (
    ValidatorUnavailable,
    assess_report,
    validate_xml,
)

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
        validate_xml(b"<Invoice/>")


def test_missing_report_and_timeout_fail_closed(monkeypatch, settings):
    monkeypatch.setattr(
        "django_xrechnung.validation.validator_home", lambda: Path("/tmp/example-kosit")
    )
    monkeypatch.setattr(
        "django_xrechnung.validation.subprocess.run",
        Mock(return_value=Mock(returncode=0)),
    )
    with pytest.raises(ValidatorUnavailable, match="no validation report"):
        validate_xml(b"<Invoice/>")
    monkeypatch.setattr(
        "django_xrechnung.validation.subprocess.run",
        Mock(side_effect=subprocess.TimeoutExpired("java", 1)),
    )
    with pytest.raises(ValidatorUnavailable, match="timed out"):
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


@pytest.mark.kosit
@pytest.mark.django_db
def test_official_validator_accepts_generated_invoice(invoice):
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert "accept" in finished.validation_report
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
