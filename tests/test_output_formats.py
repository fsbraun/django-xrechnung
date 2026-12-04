import hashlib
import io
from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.forms import modelform_factory
from lxml import etree
from pypdf import PdfReader

from django_xrechnung.artifacts import read_artifact
from django_xrechnung.cii import CIIUnavailable
from django_xrechnung.inbound_values import parse_values
from django_xrechnung.models import XRechnungInvoice, XRechnungLineItem
from django_xrechnung.services import (
    calculate_totals,
    create_adjustment,
    finalize_invoice,
)
from django_xrechnung.snapshot import freeze_invoice
from django_xrechnung.ubl import render_ubl
from django_xrechnung.validation import ValidatorUnavailable
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


@pytest.fixture
def varied_invoice(mixed_invoice):
    for position, category in [(4, "E"), (5, "AE")]:
        XRechnungLineItem.objects.create(
            invoice=mixed_invoice,
            position=position,
            description=f"{category}: Prüfung & Beratung",
            quantity=Decimal("2.001"),
            unit_price=Decimal("10.005"),
            tax_category=category,
            tax_rate=0,
        )
    mixed_invoice.tax_exemption_reason = (
        "Steuerfreie Leistung: vereinbarter Befreiungsgrund"
    )
    mixed_invoice.buyer_vat_id = "DE987654321"
    mixed_invoice.supplier_tax_id = "12/345/67890"
    mixed_invoice.supplier_identifier = "SELLER-123"
    mixed_invoice.payment_terms = "Bitte innerhalb von 30 Tagen überweisen."
    mixed_invoice.save()
    return mixed_invoice


def snapshot(invoice):
    lines = list(invoice.line_items.all())
    return freeze_invoice(invoice, lines, calculate_totals(lines))


def test_frozen_snapshot_keeps_adapters_independent(varied_invoice):
    original = snapshot(varied_invoice)
    before = render_ubl(original)
    varied_invoice.supplier_name = "Changed after snapshot"
    varied_invoice.save()
    assert render_ubl(original) == before
    with pytest.raises(TypeError):
        original.values["supplier_name"] = "overwrite"
    with pytest.raises(FrozenInstanceError):
        original.totals.net = 0
    with pytest.raises(TypeError):
        original.lines[0].values["quantity"] = 100
    with pytest.raises(TypeError):
        freeze_invoice(varied_invoice)
    with pytest.raises(AttributeError):
        _ = original.unknown_field
    assert original.total_amount == Decimal("180.55")


@pytest.mark.parametrize("kind", ["380", "381", "384"])
@pytest.mark.parametrize(
    "profile,mode",
    [
        ("xrechnung_3", "plain"),
        ("facturx_en16931", "plain"),
        pytest.param("facturx_en16931", "facturx", marks=pytest.mark.hybrid),
    ],
)
@pytest.mark.kosit
def test_cii_and_hybrid_types_match_ubl(varied_invoice, kind, profile, mode):
    invoice = varied_invoice
    if kind != "380":
        source = finalize_invoice(invoice)
        invoice = create_adjustment(
            source,
            invoice_number="FORMAT-" + kind,
            invoice_date=date(2026, 9, 10),
            invoice_type=kind,
            adjustment_reason="Korrektur & Prüfung",
        )
        invoice.due_date = date(2026, 10, 10)
        invoice.payment_account = "DE89370400440532013000"
        invoice.payment_account_name = source.payment_account_name
    invoice.xml_syntax, invoice.xml_profile, invoice.pdf_mode = "cii", profile, mode
    invoice.save()
    expected = parse_values(
        etree.fromstring(render_ubl(snapshot(invoice))), "ubl_invoice"
    )["parsed"]
    finished = finalize_invoice(invoice)
    actual = parse_values(etree.fromstring(finished.xml_content.encode()), "cii")
    assert actual["reconciliation_state"] == "accepted"
    for key in ["line_net", "net", "tax", "gross", "due"]:
        assert Decimal(actual["parsed"]["amounts"][key]) == Decimal(
            expected["amounts"][key]
        )
    for first, second in zip(actual["parsed"]["lines"], expected["lines"], strict=True):
        assert first["category"] == second["category"]
        for key in ["quantity", "price", "net", "rate"]:
            assert Decimal(first[key]) == Decimal(second[key])
    assert actual["parsed"]["supplier"]["identifier"] == "SELLER-123"
    assert actual["parsed"]["payment"]["account"] == invoice.payment_account
    assert (
        actual["parsed"]["payment"]["terms"] == invoice.payment_terms or kind == "381"
    )
    if kind != "380":
        assert actual["parsed"]["preceding_number"] == source.invoice_number
    assert finished.evidence["syntax"] == "cii"
    assert finished.evidence["profile"] == profile
    assert (
        finished.xml_sha256 == hashlib.sha256(read_artifact(finished.xml)).hexdigest()
    )
    assert (
        finished.pdf_sha256 == hashlib.sha256(read_artifact(finished.pdf)).hexdigest()
    )
    assert (
        finished.report_sha256
        == hashlib.sha256(read_artifact(finished.validation_report)).hexdigest()
    )
    if mode == "facturx":
        pdf = PdfReader(io.BytesIO(finished.pdf_content))
        assert pdf.attachments["factur-x.xml"] == [finished.xml_content.encode()]
        assert finished.evidence["hybrid"]["verapdf"] == "1.30.2"
        assert finished.evidence["hybrid"]["pdfa_check"] == "verapdf"
        assert 'isCompliant="true"' in read_artifact(finished.hybrid_report).decode()
        # The embedded XML is confirmed by hash against the issued document rather
        # than validated a second time.
        assert finished.evidence["hybrid"]["embedded_matches_validated"] is True
        assert finished.evidence["hybrid"]["attachment_sha256"] == finished.xml_sha256
    else:
        assert not finished.hybrid_report
    saved = (
        finished.xml_content,
        finished.pdf_content,
        finished.evidence,
        read_artifact(finished.hybrid_report),
    )
    assert finalize_invoice(finished).evidence == saved[2]
    finished.xml_syntax = "ubl"
    with pytest.raises(ValidationError):
        finished.save()
    finished.refresh_from_db()
    assert (
        finished.xml_content,
        finished.pdf_content,
        finished.evidence,
        read_artifact(finished.hybrid_report),
    ) == saved


@pytest.mark.parametrize(
    "values",
    [
        {"xml_syntax": "ubl", "xml_profile": "facturx_en16931"},
        {"pdf_mode": "facturx"},
        {"xml_syntax": "cii", "pdf_mode": "facturx"},
        {"xml_syntax": "bad"},
        {"xml_profile": "bad"},
        {"pdf_mode": "bad"},
    ],
)
def test_invalid_combinations_are_rejected_before_validation(
    invoice, monkeypatch, values
):
    for key, value in values.items():
        setattr(invoice, key, value)
    invoice.save()
    called = []
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated",
        lambda *a, **k: called.append(True),
    )
    with pytest.raises(ValidationError):
        finalize_invoice(invoice)
    assert not called
    invoice.refresh_from_db()
    assert invoice.status == "draft" and not invoice.evidence
    form = modelform_factory(
        XRechnungInvoice, fields=["xml_syntax", "xml_profile", "pdf_mode"]
    )(
        data={
            **{"xml_syntax": "ubl", "xml_profile": "xrechnung_3", "pdf_mode": "plain"},
            **values,
        },
        instance=invoice,
    )
    assert not form.is_valid()


def test_missing_cii_dependency_keeps_draft(invoice, monkeypatch):
    import sys

    invoice.xml_syntax = "cii"
    invoice.save()
    monkeypatch.setitem(sys.modules, "drafthorse.models.document", None)
    with pytest.raises(CIIUnavailable, match=r"\[cii\]"):
        finalize_invoice(invoice)
    invoice.refresh_from_db()
    assert not invoice.xml_content and not invoice.evidence


def test_wrong_cii_version_keeps_draft(invoice, monkeypatch):
    invoice.xml_syntax = "cii"
    invoice.save()
    monkeypatch.setattr("django_xrechnung.cii.version", lambda name: "unsupported")
    with pytest.raises(CIIUnavailable):
        finalize_invoice(invoice)


def test_missing_hybrid_checker_keeps_draft(invoice, settings):
    invoice.xml_syntax, invoice.xml_profile, invoice.pdf_mode = (
        "cii",
        "facturx_en16931",
        "facturx",
    )
    invoice.save()
    settings.DJANGO_XRECHNUNG = {
        **settings.DJANGO_XRECHNUNG,
        "VERAPDF_JAR": "",
        "PDFA_CHECK": "verapdf",
    }
    with pytest.raises(ValidatorUnavailable, match="VERAPDF_JAR"):
        finalize_invoice(invoice)
    invoice.refresh_from_db()
    assert not invoice.xml_content and not invoice.pdf_content and not invoice.evidence


def test_hybrid_is_issued_without_java_by_default(invoice, settings, monkeypatch):
    """No veraPDF, no Java: the structural checks alone let a hybrid be issued."""
    invoice.xml_syntax, invoice.xml_profile, invoice.pdf_mode = (
        "cii",
        "facturx_en16931",
        "facturx",
    )
    invoice.save()
    settings.DJANGO_XRECHNUNG = {"JAVA_BIN": "/nonexistent/java"}
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized" and finished.pdf_mode == "facturx"
    pdf = PdfReader(io.BytesIO(finished.pdf_content))
    assert pdf.attachments["factur-x.xml"] == [finished.xml_content.encode()]
    hybrid = finished.evidence["hybrid"]
    # The evidence says which check applied, and claims no veraPDF verdict.
    assert hybrid["pdfa_check"] == "structural"
    assert hybrid["embedded_matches_validated"] is True
    assert hybrid["attachment_sha256"] == finished.xml_sha256
    assert not {"verapdf", "verapdf_sha256", "report_sha256"} & set(hybrid)
    assert not finished.hybrid_report


@pytest.mark.kosit
def test_validated_hybrid_is_issued_on_the_structural_check(invoice, settings):
    """The real validator and the real worker, with veraPDF switched off.

    Runs wherever XML validation does, including the CI job that has no Java.
    """
    invoice.xml_syntax, invoice.xml_profile, invoice.pdf_mode = (
        "cii",
        "facturx_en16931",
        "facturx",
    )
    invoice.save()
    settings.DJANGO_XRECHNUNG = {
        **settings.DJANGO_XRECHNUNG,
        "PDFA_CHECK": "structural",
    }
    finished = finalize_invoice(invoice)
    assert finished.evidence["hybrid"]["pdfa_check"] == "structural"
    assert finished.evidence["hybrid"]["attachment_sha256"] == finished.xml_sha256
    assert not finished.hybrid_report


def test_hybrid_failure_is_atomic_and_retry_can_succeed(invoice, monkeypatch):
    from django_xrechnung.hybrid import HybridEvidence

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

    def reject(*args, **kwargs):
        raise ValidationError("PDF/A rejected")

    monkeypatch.setattr("django_xrechnung.hybrid.validate_hybrid", reject)
    with pytest.raises(ValidationError, match="PDF/A"):
        finalize_invoice(invoice)
    invoice.refresh_from_db()
    assert (
        invoice.status == "draft" and not invoice.evidence and not invoice.hybrid_report
    )
    monkeypatch.setattr(
        "django_xrechnung.hybrid.validate_hybrid",
        # The hash must match the issued XML, which is what finalization confirms.
        lambda pdf, xml, config, **kwargs: HybridEvidence(
            "pdf-report",
            {
                "test_substitute": True,
                "attachment_sha256": hashlib.sha256(xml).hexdigest(),
            },
        ),
    )
    finished = finalize_invoice(invoice)
    assert (
        finished.evidence["hybrid"]["report_sha256"]
        == hashlib.sha256(b"pdf-report").hexdigest()
    )
    assert finished.evidence["hybrid"]["embedded_matches_validated"] is True
    adjusted = create_adjustment(
        finished,
        invoice_number="COPY",
        invoice_date=date(2026, 9, 10),
        invoice_type="384",
        adjustment_reason="Correction",
    )
    assert (adjusted.xml_syntax, adjusted.xml_profile, adjusted.pdf_mode) == (
        "cii",
        "facturx_en16931",
        "facturx",
    )
    assert (
        not adjusted.evidence and not adjusted.hybrid_report and not adjusted.xml_sha256
    )


def test_artifact_evidence_cannot_be_assigned(invoice):
    invoice.evidence = {"provenance": "issued"}
    with pytest.raises(ValidationError, match="artifacts"):
        invoice.save()


@pytest.mark.hybrid
@pytest.mark.kosit
def test_multipage_german_hybrid_has_embedded_fonts(varied_invoice):
    invoice = varied_invoice
    for position in range(6, 36):
        XRechnungLineItem.objects.create(
            invoice=invoice,
            position=position,
            description="Überprüfung für Müller & Söhne: Straße, Größe, Maß. " * 8,
            quantity=1,
            unit_price=10,
        )
    invoice.xml_syntax, invoice.xml_profile, invoice.pdf_mode = (
        "cii",
        "facturx_en16931",
        "facturx",
    )
    invoice.save()
    invoice = finalize_invoice(invoice)
    reader = PdfReader(io.BytesIO(bytes(invoice.pdf_content)))
    assert len(reader.pages) > 1
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert "Müller" in text and "Größe" in text
    assert invoice.evidence["hybrid"]["pages"] == len(reader.pages)


def test_all_stages_use_one_configuration_snapshot(invoice, monkeypatch, settings):
    from django_xrechnung.hybrid import HybridEvidence

    invoice.xml_syntax, invoice.xml_profile, invoice.pdf_mode = (
        "cii",
        "facturx_en16931",
        "facturx",
    )
    invoice.save()
    settings.DJANGO_XRECHNUNG = {
        "JAVA_BIN": "original-java",
        "VALIDATION_LIMITS": {"seconds": 90},
    }
    monkeypatch.setattr("django_xrechnung.hybrid.checker", lambda config: None)

    def validate(xml, **kwargs):
        settings.DJANGO_XRECHNUNG["JAVA_BIN"] = "different-java"
        settings.DJANGO_XRECHNUNG["VALIDATION_LIMITS"]["seconds"] = 1
        assert kwargs["settings"]["JAVA_BIN"] == "original-java"
        return accepted_validation(xml)

    def hybrid(pdf, xml, config, *, jar=None):
        assert config["JAVA_BIN"] == "original-java"
        assert config["VALIDATION_LIMITS"]["seconds"] == 90
        return HybridEvidence(
            "report", {"attachment_sha256": hashlib.sha256(xml).hexdigest()}
        )

    monkeypatch.setattr("django_xrechnung.validation.validate_generated", validate)
    monkeypatch.setattr("django_xrechnung.hybrid.validate_hybrid", hybrid)
    assert finalize_invoice(invoice).status == "finalized"


def test_cii_carries_every_optional_field_it_is_given(varied_invoice, monkeypatch):
    """Optional fields are the ones a wrong mapping hides: nothing errors, the
    document is simply missing what the buyer needs to pay or reconcile it."""
    from django_xrechnung.cii import render_cii

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    varied_invoice.payment_account_name = "Müller & Söhne GmbH"
    varied_invoice.save()
    source = finalize_invoice(varied_invoice)
    corrected = create_adjustment(
        source,
        invoice_number="CII-CORRECTED",
        invoice_date=date(2026, 9, 10),
        invoice_type="384",
        adjustment_reason="Menge korrigiert",
    )
    corrected.payment_terms = "Bitte innerhalb von 30 Tagen überweisen."
    corrected.payment_account_name = "Müller & Söhne GmbH"
    corrected.supplier_identifier = "SELLER-123"
    corrected.due_date = date(2026, 10, 10)
    corrected.save()

    root = etree.fromstring(render_cii(snapshot(corrected)))
    text = etree.tostring(root, encoding="unicode")

    assert "Menge korrigiert" in text  # adjustment reason as an included note
    assert "SELLER-123" in text  # seller identifier
    assert "Müller &amp; Söhne GmbH" in text  # payee account name
    assert "Bitte innerhalb von 30 Tagen" in text  # payment terms
    assert corrected.due_date.strftime("%Y%m%d") in text
    # The corrected invoice names the document it replaces, so it can be matched.
    assert source.invoice_number in text
    assert source.invoice_date.strftime("%Y%m%d") in text


def test_cii_omits_optional_fields_that_are_not_set(invoice):
    from django_xrechnung.cii import render_cii

    invoice.supplier_identifier = ""
    invoice.payment_account_name = ""
    invoice.payment_terms = ""
    invoice.adjustment_reason = ""
    invoice.save()
    text = etree.tostring(
        etree.fromstring(render_cii(snapshot(invoice))), encoding="unicode"
    )
    assert "IncludedNote" not in text
    assert "InvoiceReferencedDocument" not in text
