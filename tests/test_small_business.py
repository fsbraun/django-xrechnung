"""Kleinunternehmer (§ 19 UStG): invoices without VAT, as category E.

Small businesses under § 19 UStG charge no VAT and must say why. EN 16931 has no
category of its own for them; the KoSIT guidance is "Exempt from VAT" (E) with
the § 19 notice as the exemption reason (BT-120). These tests hold the app to that
against the official validator, with and without a VAT ID.
"""

from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from pypdf import PdfReader

from django_xrechnung.services import finalize_invoice, validate_invoice

NOTICE = "Gemäß § 19 UStG wird keine Umsatzsteuer berechnet."


def small_business(invoice, **seller):
    for field, value in seller.items():
        setattr(invoice, field, value)
    invoice.tax_exemption_reason = NOTICE
    invoice.save()
    for line in invoice.line_items.all():
        line.tax_category = "E"
        line.tax_rate = 0
        line.save()
    invoice.refresh_from_db()
    return invoice


# Most Kleinunternehmer have only the tax number from the Finanzamt. BT-32 carries
# it, which satisfies BR-E-02; BR-CO-26 still wants an identifier for the seller,
# here BT-29.
TAX_NUMBER_ONLY = {
    "supplier_vat_id": "",
    "supplier_tax_id": "12/345/67890",
    "supplier_identifier": "12/345/67890",
}
WITH_VAT_ID = {"supplier_vat_id": "DE123456789"}


def test_no_vat_is_charged(invoice):
    totals = validate_invoice(small_business(invoice, **TAX_NUMBER_ONLY), list(invoice.line_items.all()))
    assert totals.tax == 0
    assert totals.payable == totals.net
    assert totals.breakdown == (("E", 0, totals.net, 0),)


def test_the_notice_is_required(invoice):
    small_business(invoice, **TAX_NUMBER_ONLY)
    invoice.tax_exemption_reason = ""
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, list(invoice.line_items.all()))
    assert "tax_exemption_reason" in error.value.message_dict


def test_without_vat_id_a_seller_identifier_is_required(invoice):
    small_business(invoice, **{**TAX_NUMBER_ONLY, "supplier_identifier": ""})
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, list(invoice.line_items.all()))
    assert "supplier_identifier" in error.value.message_dict


@pytest.mark.kosit
@pytest.mark.parametrize("output_format", ["xrechnung_ubl", "xrechnung_cii", "facturx_cii"])
@pytest.mark.parametrize("seller", [TAX_NUMBER_ONLY, WITH_VAT_ID], ids=["tax-number", "vat-id"])
def test_kosit_accepts_a_small_business_invoice(invoice, output_format, seller):
    if output_format != "xrechnung_ubl":
        pytest.importorskip("drafthorse")
    invoice.output_format = output_format
    small_business(invoice, **seller)
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert finished.tax_amount == 0
    assert NOTICE in finished.xml_content
    pdf = PdfReader(BytesIO(bytes(finished.pdf_content)))
    text = " ".join(" ".join(page.extract_text() for page in pdf.pages).split())
    assert NOTICE in text
