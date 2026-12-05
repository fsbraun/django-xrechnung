from io import BytesIO

import pytest
from lxml import etree
from pypdf import PdfReader

from django_xrechnung.models import XRechnungLineItem
from django_xrechnung.pdf import render_pdf
from django_xrechnung.services import calculate_totals
from django_xrechnung.ubl import CUSTOMIZATION_ID, NS, render_ubl

pytestmark = pytest.mark.django_db


def test_xml_and_pdf_share_data_and_escape_text(invoice):
    lines = list(invoice.line_items.all())
    totals = calculate_totals(lines)
    xml = render_ubl(invoice, lines, totals)
    root = etree.fromstring(xml)
    namespaces = {k: v for k, v in NS.items() if k}
    assert root.find("cbc:CustomizationID", namespaces).text == CUSTOMIZATION_ID
    assert (
        root.find("cac:InvoiceLine/cac:Item/cbc:Name", namespaces).text
        == lines[0].description
    )
    assert (
        root.find("cac:LegalMonetaryTotal/cbc:PayableAmount", namespaces).text
        == "119.00"
    )
    pdf = render_pdf(invoice, lines, totals)
    reader = PdfReader(BytesIO(pdf))
    assert len(reader.pages) == 1
    text = reader.pages[0].extract_text()
    for value in [
        invoice.invoice_number,
        invoice.supplier_name,
        invoice.buyer_name,
        invoice.buyer_reference,
        invoice.payment_account,
        lines[0].description,
        # German, as the document language is: decimal commas.
        "100,00 EUR",
        "19,00 EUR",
        "119,00 EUR",
        "09.10.2026",
    ]:
        assert value in text
    assert render_pdf(invoice, lines, totals) == pdf


def test_pdf_spans_pages_and_repeats_table_header(invoice):
    for position in range(2, 75):
        XRechnungLineItem.objects.create(
            invoice=invoice,
            position=position,
            description=f"Position {position}: "
            + "Längere Beschreibung & Prüfung " * 10,
            unit_price="1.234567",
            quantity="0.333",
        )
    lines = list(invoice.line_items.all())
    totals = calculate_totals(lines)
    reader = PdfReader(BytesIO(render_pdf(invoice, lines, totals)))
    assert len(reader.pages) > 2
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert "Position 74:" in text
    assert "1,234567" in text
    assert f"{totals.payable:.2f} EUR".replace(".", ",") in text
    assert "Leistung" in reader.pages[1].extract_text()
    for index, page in enumerate(reader.pages, 1):
        assert f"Seite {index}" in page.extract_text()
