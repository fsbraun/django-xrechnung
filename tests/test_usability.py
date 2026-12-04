"""Localized messages, environment checks and draft readiness."""

import json
from pathlib import Path

import pytest
from django.core.checks import Error, Warning
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.functional import Promise
from django.utils.translation import override

from django_xrechnung.checks import check_configuration, check_environment
from django_xrechnung.models import ReceivedDocument, XRechnungInvoice
from django_xrechnung.services import validate_invoice
from django_xrechnung.views import blocking_issues, issue_label


def test_validation_messages_are_translated(invoice_factory, db):
    """The message is the part a user has to act on, so it must translate too."""
    draft = invoice_factory(buyer_reference="", payment_account="")
    lines = list(draft.line_items.all())
    with override("de"):
        with pytest.raises(ValidationError) as raised:
            validate_invoice(draft, lines)
        messages = raised.value.message_dict
    assert messages["buyer_reference"] == ["Für den Abschluss einer XRechnung erforderlich."]
    assert "IBAN ohne Leerzeichen" in messages["payment_account"][0]


def test_finalized_guard_messages_are_translated(invoice):
    from django.db import models

    models.QuerySet.update(
        XRechnungInvoice.objects.filter(pk=invoice.pk), status="finalized"
    )
    invoice.refresh_from_db()
    with override("de"):
        with pytest.raises(ValidationError, match="nicht bearbeitet werden"):
            invoice.save()
    # API-misuse messages stay in English: they are read by a developer, not a user.
    with override("de"):
        with pytest.raises(ValidationError, match="bulk updates bypass"):
            XRechnungInvoice.objects.filter(pk=invoice.pk).update(buyer_name="x")


@pytest.mark.django_db(transaction=True)
def test_localized_messages_stay_json_safe(accountant):
    """findings is a JSONField: a lazy proxy reaching it would break serialization."""
    from django_xrechnung.inbound import create_inbox, ingest_document

    inbox = create_inbox(user=accountant, name="Inbox")
    document, _ = ingest_document(inbox.pk, b"<not-an-invoice/>", user=accountant)
    attempt = document.latest_attempt
    # Round-trips through the database, which only accepts real strings.
    attempt.refresh_from_db()
    json.dumps(attempt.findings)
    assert ReceivedDocument.objects.get(pk=document.pk)
    assert not any(isinstance(f, Promise) for f in attempt.findings)


def test_environment_check_warns_when_nothing_is_configured(settings):
    settings.DJANGO_XRECHNUNG = {}
    messages = check_environment(None)
    ids = {m.id for m in messages}
    assert "django_xrechnung.W001" in ids  # KOSIT_HOME absent: drafts only
    # A project that only drafts invoices is valid, so nothing is an error.
    assert not [m for m in messages if isinstance(m, Error)]
    assert all(m.hint for m in messages if isinstance(m, Warning))


@pytest.mark.parametrize(
    ("supplied", "expected"),
    [
        ({"KOSIT_HOME": "/definitely/not/installed"}, "django_xrechnung.E005"),
        ({"VERAPDF_JAR": "/definitely/not/a.jar"}, "django_xrechnung.E006"),
        ({"PDFA_CHECK": "strict"}, "django_xrechnung.E010"),
        ({"PDFA_CHECK": "verapdf"}, "django_xrechnung.E011"),
        ({"KOSIT_URL": "file:///etc/passwd"}, "django_xrechnung.E007"),
    ],
)
def test_environment_check_errors_on_broken_configuration(settings, supplied, expected):
    settings.DJANGO_XRECHNUNG = supplied
    messages = check_environment(None)
    assert expected in {m.id for m in messages}
    assert any(isinstance(m, Error) for m in messages)


def test_environment_check_is_cheap_enough_for_every_command(settings):
    """It runs on every manage.py command, so it must not import WeasyPrint."""
    import sys
    import time

    settings.DJANGO_XRECHNUNG = {}
    sys.modules.pop("weasyprint", None)
    start = time.perf_counter()
    check_configuration(None)
    check_environment(None)
    elapsed = time.perf_counter() - start
    assert "weasyprint" not in sys.modules
    assert elapsed < 0.5, elapsed


def test_readiness_lists_what_is_missing_with_readable_labels(invoice_factory):
    draft = invoice_factory(buyer_reference="", payment_account="")
    issues = blocking_issues(draft, list(draft.line_items.all()))
    labels = {str(issue["label"]) for issue in issues}
    assert "Buyer reference" in labels and "Payment account" in labels


def test_readiness_is_empty_for_a_complete_draft_and_a_finalized_invoice(invoice):
    assert blocking_issues(invoice, list(invoice.line_items.all())) == []
    XRechnungInvoice.objects.filter(pk=invoice.pk).update  # noqa: B018
    from django.db import models

    models.QuerySet.update(
        XRechnungInvoice.objects.filter(pk=invoice.pk), status="finalized"
    )
    invoice.refresh_from_db()
    assert blocking_issues(invoice, []) == []  # never re-checks an issued invoice


def test_issue_labels_cover_non_field_keys(invoice):
    assert str(issue_label(invoice, "line_items")) == "Invoice lines"
    assert str(issue_label(invoice, "line_3_tax")) == "Line 3"
    assert str(issue_label(invoice, "__all__")) == "Invoice"
    assert str(issue_label(invoice, "buyer_reference")) == "Buyer reference"


def test_detail_page_shows_readiness(client, accountant, invoice, invoice_factory):
    client.force_login(accountant)

    def body(obj):
        url = reverse("django_xrechnung:invoice_detail", kwargs={"pk": obj.pk})
        return client.get(url).content.decode()

    assert "Ready to finalize" in body(invoice)
    incomplete = invoice_factory(owner=accountant, payment_account="")
    page = body(incomplete)
    assert "Still needed before this invoice can be issued" in page
    assert "Payment account" in page
    with override("de"):
        assert "Noch erforderlich" in body(incomplete)


def test_embedded_invoice_must_match_the_validated_document(invoice, monkeypatch):
    """The hash confirmation replaces a second validator run, so it must bite."""
    import hashlib

    from django_xrechnung.hybrid import HybridEvidence
    from django_xrechnung.services import finalize_invoice
    from tests.validation_helpers import accepted_validation

    invoice.xml_syntax, invoice.xml_profile, invoice.pdf_mode = (
        "cii",
        "facturx_en16931",
        "facturx",
    )
    invoice.save()
    monkeypatch.setattr("django_xrechnung.hybrid.checker", lambda settings: None)
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    monkeypatch.setattr(
        "django_xrechnung.hybrid.validate_hybrid",
        lambda pdf, xml, config, **kw: HybridEvidence(
            "pdf-report", {"attachment_sha256": hashlib.sha256(b"different").hexdigest()}
        ),
    )
    with pytest.raises(ValidationError, match="does not match the validated document"):
        finalize_invoice(invoice)
    invoice.refresh_from_db()
    assert invoice.status == "draft" and not invoice.evidence


def test_installation_is_verified_once_per_process(tmp_path):
    """Hashing the whole installation per document dominated validation cost."""
    import time

    from django_xrechnung.kosit_runner import ValidatorUnavailable, validator_home
    from tests.validation_helpers import fake_kosit_home

    home = fake_kosit_home(tmp_path / "kosit")
    validator_home(configured=str(home))
    start = time.perf_counter()
    for _ in range(50):
        validator_home(configured=str(home))
    assert (time.perf_counter() - start) / 50 < 0.002

    # A changed manifest invalidates what was verified.
    (home / "manifest.json").write_text('{"version": "wrong", "files": {}}')
    with pytest.raises(ValidatorUnavailable):
        validator_home(configured=str(home))


def test_output_format_is_one_choice_not_three_coupled_fields(invoice):
    """Eight combinations of three fields, four valid; the user picks once."""
    from django_xrechnung.admin import XRechnungInvoiceForm
    from django_xrechnung.models import OUTPUT_FORMATS, XRechnungInvoice

    def payload(**over):
        data = {
            f.name: getattr(invoice, f.name) or ""
            for f in XRechnungInvoice._meta.fields
            if f.editable and f.name != "id"
        }
        data["owner"] = invoice.owner_id or ""
        return {**data, **over}

    for key, (syntax, profile, mode, _label) in OUTPUT_FORMATS.items():
        form = XRechnungInvoiceForm(payload(output_format=key), instance=invoice)
        assert form.is_valid(), (key, form.errors)
        saved = form.save(commit=False)
        assert (saved.xml_syntax, saved.xml_profile, saved.pdf_mode) == (
            syntax,
            profile,
            mode,
        )
        # Every offered choice is one the model accepts, so clean() cannot reject it.
        saved.full_clean(exclude=["owner"])
        assert saved.output_format == key

    # The coupled fields are not editable directly, so no invalid pair can be posted.
    form = XRechnungInvoiceForm(payload(output_format="xrechnung_ubl"), instance=invoice)
    assert not {"xml_syntax", "xml_profile", "pdf_mode"} & set(form.fields)


def test_rule_violations_lead_the_findings(tmp_path, monkeypatch):
    """A rejected receipt says why before it says what else it noticed.

    Driven through process_receipt itself: the inspect worker really runs and adds
    its parsing notes, and only then does validation reject.
    """
    import django_xrechnung.inbound_processing as processing
    from django_xrechnung.inbound import DEFAULT_LIMITS
    from tests.validation_helpers import fake_kosit_home

    REJECTED = (
        b'<rep:report xmlns:rep="http://www.xoev.de/de/validator/varl/1">'
        b'<rep:assessment><rep:reject/></rep:assessment>'
        b'<rep:message level="error" code="BR-DE-15">Buyer reference is required.'
        b"</rep:message></rep:report>"
    )
    home = fake_kosit_home(tmp_path / "kosit")
    monkeypatch.setattr(processing, "validator_home", lambda **kw: home)
    monkeypatch.setattr(processing, "daemon_version", lambda url, **kw: "1.6.3")
    monkeypatch.setattr(
        processing, "daemon_report", lambda url, xml, **kw: (406, REJECTED)
    )
    result = processing.process_receipt(
        Path("tests/fixtures/valid_invoice.xml").read_bytes(),
        {"KOSIT_HOME": str(home), "KOSIT_URL": "http://127.0.0.1:1"},
        {**DEFAULT_LIMITS, "seconds": 60},
    )
    assert result.validation_state == "rejected"
    assert result.findings[0].startswith("BR-DE-15"), result.findings
    # The parsing notes are kept, just no longer ahead of the reason for rejection.
    assert any("unmodeled" in f.lower() for f in result.findings[1:])


def test_receipt_review_renders_tables_not_a_json_blob():
    """The parsed snapshot is shown as parties/lines/checks; JSON is the fallback."""
    source = Path(
        "django_xrechnung/templates/admin/django_xrechnung/receipt_review.html"
    ).read_text()
    for caption in ("Parties", "Invoice lines", "Reconciliation checks"):
        assert caption in source
    assert "<details>" in source and "row.parsed" in source
    # Was assembled by the view but never rendered.
    assert "row.reconciliation" not in source
