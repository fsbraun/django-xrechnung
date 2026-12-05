from decimal import Decimal
from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from lxml import etree
from pypdf import PdfReader

from django_xrechnung.services import finalize_invoice, validate_invoice
from django_xrechnung.ubl import NS
from django_xrechnung.validation import validate_xml

pytestmark = pytest.mark.django_db


def test_mixed_vat_rounds_each_rate_group(mixed_invoice):
    totals = validate_invoice(mixed_invoice, list(mixed_invoice.line_items.all()))
    assert totals.breakdown == (
        ("S", Decimal("7"), Decimal("20.10"), Decimal("1.41")),
        ("S", Decimal("19"), Decimal("100.00"), Decimal("19.00")),
    )
    assert totals.payable == Decimal("140.51")
    # Rounding each reduced-rate line's VAT separately would wrongly yield 1.40.
    assert mixed_invoice.tax_amount == Decimal("20.41")


@pytest.mark.parametrize("operation", ["change_rate", "delete"])
def test_groups_reconcile_after_edits(mixed_invoice, operation):
    line = mixed_invoice.line_items.get(position=1)
    if operation == "change_rate":
        line.tax_rate = Decimal("7")
        line.save()
        expected = (Decimal("120.10"), Decimal("8.41"), Decimal("128.51"))
    else:
        line.delete()
        expected = (Decimal("20.10"), Decimal("1.41"), Decimal("21.51"))
    mixed_invoice.refresh_from_db()
    totals = validate_invoice(mixed_invoice, list(mixed_invoice.line_items.all()))
    assert (totals.net, totals.tax, totals.payable) == expected
    assert len(totals.breakdown) == 1


def test_unusual_rate_is_warned_about(mixed_invoice):
    from django_xrechnung.rules import invoice_warnings

    line = mixed_invoice.line_items.get(position=2)
    line.tax_rate = Decimal("8")
    line.save()
    mixed_invoice.refresh_from_db()
    lines = list(mixed_invoice.line_items.all())
    validate_invoice(mixed_invoice, lines)
    (warning,) = invoice_warnings(mixed_invoice, lines)
    assert "Line 2: 8 percent" in str(warning)


def test_mixed_breakdown_visible_in_html_and_json(client, accountant, mixed_invoice):
    client.force_login(accountant)
    response = client.get(
        reverse("django_xrechnung:invoice_detail", args=[mixed_invoice.pk])
    )
    assert response.status_code == 200
    assert "VAT 7.00% on 20.10 EUR: 1.41 EUR" in response.content.decode()
    assert "VAT 19.00% on 100.00 EUR: 19.00 EUR" in response.content.decode()
    response = client.get(
        reverse("django_xrechnung:api_invoice_detail", args=[mixed_invoice.pk])
    )
    assert response.json()["vat_breakdown"] == [
        {
            "category": "S",
            "rate": "7.00",
            "taxable_amount": "20.10",
            "tax_amount": "1.41",
        },
        {
            "category": "S",
            "rate": "19.00",
            "taxable_amount": "100.00",
            "tax_amount": "19.00",
        },
    ]


@pytest.mark.kosit
def test_mixed_invoice_validates_and_documents_agree(mixed_invoice):
    finished = finalize_invoice(mixed_invoice)
    namespaces = {name: uri for name, uri in NS.items() if name}
    root = etree.fromstring(finished.xml_content.encode())
    subtotals = root.findall("cac:TaxTotal/cac:TaxSubtotal", namespaces)
    assert [
        (
            node.find("cac:TaxCategory/cbc:Percent", namespaces).text,
            node.find("cbc:TaxableAmount", namespaces).text,
            node.find("cbc:TaxAmount", namespaces).text,
        )
        for node in subtotals
    ] == [("7.00", "20.10", "1.41"), ("19.00", "100.00", "19.00")]
    assert (
        root.find("cac:LegalMonetaryTotal/cbc:PayableAmount", namespaces).text
        == "140.51"
    )
    reader = PdfReader(BytesIO(bytes(finished.pdf_content)))
    text = " ".join(" ".join(page.extract_text() for page in reader.pages).split())
    for value in [
        "Umsatzsteuer 7 % auf 20,10 EUR",
        "Umsatzsteuer 19 % auf 100,00 EUR",
        "1,41 EUR",
        "140,51 EUR",
    ]:
        assert value in text
    # Total VAT is unchanged, but allocating taxable amounts to the wrong rate is invalid.
    subtotals[0].find("cbc:TaxableAmount", namespaces).text = "21.10"
    subtotals[1].find("cbc:TaxableAmount", namespaces).text = "99.00"
    with pytest.raises(ValidationError):
        validate_xml(etree.tostring(root))
