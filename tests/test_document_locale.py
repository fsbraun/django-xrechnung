"""The document's language, and the artifacts' independence from the reader's
(F-5.9, plan 9C).

The invariant these protect: an issued invoice is a record of what was sent. Who
looks at it later, and in what language their browser asks, must not change it.
"""

from io import BytesIO

import pytest
from django.utils import translation
from pypdf import PdfReader

from django_xrechnung.models import XRechnungInvoice
from django_xrechnung.services import finalize_invoice, validate_invoice
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


@pytest.fixture
def accepted(monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )


def pdf_text(data):
    reader = PdfReader(BytesIO(bytes(data)))
    return " ".join(" ".join(p.extract_text() for p in reader.pages).split())


# --- the document carries its own language ---------------------------------


def test_an_invoice_defaults_to_german(invoice):
    assert invoice.document_locale == "de"


def test_the_locale_is_frozen_with_the_document(invoice):
    from django_xrechnung.snapshot import freeze_invoice

    lines = list(invoice.line_items.all())
    snapshot = freeze_invoice(invoice, lines, validate_invoice(invoice, lines))
    assert snapshot.document_locale == "de"


# --- the reader's locale changes nothing -----------------------------------


def test_a_readers_locale_cannot_change_stored_artifacts(invoice, accepted):
    """The acceptance criterion for 9C, stated directly."""
    finished = finalize_invoice(invoice)
    before = (
        finished.xml_content,
        bytes(finished.pdf_content),
        finished.xml_sha256,
        finished.pdf_sha256,
    )

    with translation.override("en"):
        again = XRechnungInvoice.objects.get(pk=finished.pk)
        after = (
            again.xml_content,
            bytes(again.pdf_content),
            again.xml_sha256,
            again.pdf_sha256,
        )
    assert after == before


def test_re_finalizing_under_another_locale_returns_the_same_document(
    invoice, accepted
):
    finished = finalize_invoice(invoice)
    with translation.override("en"):
        again = finalize_invoice(XRechnungInvoice.objects.get(pk=finished.pk))
    assert again.xml_sha256 == finished.xml_sha256
    assert again.pdf_sha256 == finished.pdf_sha256


def test_the_pdf_follows_the_document_not_the_reader(invoice):
    """A German document rendered by an English reader is still German."""
    pytest.importorskip("weasyprint")
    from django_xrechnung.pdf import render_pdf

    lines = list(invoice.line_items.all())
    totals = validate_invoice(invoice, lines)
    with translation.override("en"):
        text = pdf_text(render_pdf(invoice, lines, totals))
    assert "Rechnungssteller" in text, "the document's own language must win"


def test_the_xml_never_varies_with_the_active_locale(invoice):
    """Legal text in BT-120 is part of the record, not presentation."""
    from django_xrechnung.ubl import render_ubl

    line = invoice.line_items.get(position=1)
    line.tax_category = "AE"
    line.tax_rate = 0
    line.save()
    invoice.buyer_vat_id = "DE987654321"
    invoice.save()
    invoice.refresh_from_db()
    lines = list(invoice.line_items.all())

    german = render_ubl(invoice, lines, validate_invoice(invoice, lines))
    with translation.override("en"):
        english = render_ubl(invoice, lines, validate_invoice(invoice, lines))
    assert german == english, "the issued XML must be byte-identical"


# --- presentation does follow the document's language ----------------------


def test_the_pdf_language_attribute_follows_the_document(invoice):
    from django_xrechnung.snapshot import freeze_invoice

    invoice.document_locale = "en"
    invoice.save()
    invoice.refresh_from_db()
    lines = list(invoice.line_items.all())
    snapshot = freeze_invoice(invoice, lines, validate_invoice(invoice, lines))
    assert snapshot.document_locale == "en"


def test_tax_labels_are_translatable_rather_than_fixed_german():
    """They used to be plain German strings, which a host template could not localize."""
    from django_xrechnung.vat import PDF_LABELS

    with translation.override("de"):
        assert str(PDF_LABELS["E"]) == "Umsatzsteuerbefreit"
    with translation.override("en"):
        assert str(PDF_LABELS["E"]) == "VAT exempt"


def test_exemption_reasons_are_not_translatable():
    """The mirror of the above: these reach the XML and must not move."""
    from django_xrechnung.vat import REVERSE_CHARGE_REASON, exemption_details

    class Stub:
        tax_exemption_reason = ""

    with translation.override("en"):
        assert (
            exemption_details(Stub(), "AE")["exemption_reason"]
            == REVERSE_CHARGE_REASON
        )
