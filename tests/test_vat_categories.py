from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from lxml import etree
from pypdf import PdfReader

from django_xrechnung.models import XRechnungLineItem
from django_xrechnung.services import (
    create_adjustment,
    finalize_invoice,
    validate_invoice,
)
from django_xrechnung.ubl import NS
from django_xrechnung.validation import validate_xml
from django_xrechnung.vat import REVERSE_CHARGE_REASON

pytestmark = pytest.mark.django_db
REASON = "Steuerfreie Leistung: vereinbarter Befreiungsgrund & <Nachweis>"


def set_category(invoice, category):
    line = invoice.line_items.get(position=1)
    line.tax_category = category
    line.tax_rate = Decimal("0")
    line.save()
    invoice.tax_exemption_reason = REASON if category == "E" else ""
    invoice.buyer_vat_id = "DE987654321" if category == "AE" else ""
    invoice.save()
    return invoice


@pytest.fixture
def all_categories(mixed_invoice):
    for position, category in [(4, "E"), (5, "AE")]:
        XRechnungLineItem.objects.create(
            invoice=mixed_invoice,
            position=position,
            description=f"{category} item",
            quantity=Decimal("2.001"),
            unit_price=Decimal("10.005"),
            tax_category=category,
            tax_rate=Decimal("0"),
        )
    mixed_invoice.tax_exemption_reason = REASON
    mixed_invoice.buyer_vat_id = "DE987654321"
    mixed_invoice.save()
    return mixed_invoice


@pytest.mark.parametrize("category", ["E", "AE"])
def test_untaxed_category_totals(invoice, category):
    set_category(invoice, category)
    totals = validate_invoice(invoice, list(invoice.line_items.all()))
    assert totals.breakdown == ((category, Decimal("0"), Decimal("100"), Decimal("0")),)
    assert invoice.tax_amount == 0 and invoice.total_amount == 100


def test_mixed_categories_round_and_recalculate_independently(all_categories):
    totals = validate_invoice(all_categories, list(all_categories.line_items.all()))
    assert totals.breakdown == (
        ("AE", Decimal("0"), Decimal("20.02"), Decimal("0")),
        ("E", Decimal("0"), Decimal("20.02"), Decimal("0")),
        ("S", Decimal("7"), Decimal("20.10"), Decimal("1.41")),
        ("S", Decimal("19"), Decimal("100"), Decimal("19")),
    )
    assert totals.payable == Decimal("180.55")
    line = all_categories.line_items.get(position=4)
    line.tax_category = "AE"
    line.save()
    all_categories.tax_exemption_reason = ""
    all_categories.save()
    totals = validate_invoice(all_categories, list(all_categories.line_items.all()))
    assert totals.breakdown[0][2] == Decimal("40.04")
    line.delete()
    all_categories.refresh_from_db()
    assert all_categories.total_amount == Decimal("160.53")


@pytest.mark.parametrize("category", ["E", "AE"])
def test_nonzero_rate_is_rejected_on_finalization(invoice, category):
    set_category(invoice, category)
    line = invoice.line_items.get()
    line.tax_rate = 19
    line.save()
    invoice.refresh_from_db()
    with pytest.raises(ValidationError, match="zero VAT rate"):
        finalize_invoice(invoice)
    invoice.refresh_from_db()
    assert (
        invoice.status == "draft"
        and not invoice.xml_content
        and not invoice.pdf_content
    )


@pytest.mark.parametrize("reason", ["", "   "])
def test_exemption_reason_required(invoice, reason):
    set_category(invoice, "E")
    invoice.tax_exemption_reason = reason
    invoice.save()
    with pytest.raises(ValidationError):
        finalize_invoice(invoice)


def test_exemption_reason_rejects_control_characters_before_storage(invoice):
    """Rejected at save on every backend, not left to the database to refuse."""
    set_category(invoice, "E")
    invoice.tax_exemption_reason = "Bad\x00reason"
    with pytest.raises(ValidationError, match="control characters"):
        invoice.save()
    invoice.refresh_from_db()
    assert "\x00" not in invoice.tax_exemption_reason


def test_reason_not_allowed_on_standard_invoice(invoice):
    invoice.tax_exemption_reason = REASON
    invoice.save()
    with pytest.raises(ValidationError, match="no exempt"):
        finalize_invoice(invoice)


@pytest.mark.parametrize("vat_id", ["", "INVALID", "FR123456789"])
def test_reverse_charge_requires_supported_buyer_vat_id(invoice, vat_id):
    set_category(invoice, "AE")
    invoice.buyer_vat_id = vat_id
    invoice.save()
    with pytest.raises(ValidationError):
        finalize_invoice(invoice)


@pytest.mark.parametrize("category", ["E", "AE"])
def test_national_seller_tax_id_supported(invoice, category):
    set_category(invoice, category)
    invoice.supplier_vat_id = ""
    invoice.supplier_tax_id = "12/345/67890"
    invoice.supplier_identifier = "SELLER-1"
    invoice.save()
    validate_invoice(invoice, list(invoice.line_items.all()))
    invoice.supplier_tax_id = ""
    invoice.save()
    with pytest.raises(ValidationError, match="seller VAT ID or national"):
        finalize_invoice(invoice)


def test_a_standard_rated_line_cannot_have_a_zero_rate(invoice):
    """S means "standard rated", so zero is not one of its rates."""
    line = invoice.line_items.get()
    line.tax_rate = 0
    line.save()
    invoice.refresh_from_db()
    with pytest.raises(ValidationError, match="Standard-rated lines carry a rate"):
        finalize_invoice(invoice)


def test_zero_rated_is_now_a_supported_category(invoice):
    """Z used to be rejected outright; it is supported as of plan 8C.2."""
    line = invoice.line_items.get()
    line.tax_category = "Z"
    line.tax_rate = 0
    line.save()
    invoice.refresh_from_db()
    assert validate_invoice(invoice, list(invoice.line_items.all())) is not None


def test_admin_html_json_show_categories_and_reasons(
    client, accountant, all_categories
):
    client.force_login(accountant)
    response = client.get(
        reverse(
            "admin:django_xrechnung_xrechnunginvoice_change", args=[all_categories.pk]
        )
    )
    content = response.content.decode()
    assert 'name="tax_exemption_reason"' in content
    assert 'value="AE"' in content and 'value="E"' in content
    response = client.get(
        reverse("django_xrechnung:invoice_detail", args=[all_categories.pk])
    )
    content = response.content.decode()
    assert "Exempt from VAT" in content and "Reverse charge" in content
    assert "&amp; &lt;Nachweis&gt;" in content
    data = client.get(
        reverse("django_xrechnung:api_invoice_detail", args=[all_categories.pk])
    ).json()
    groups = {group["category"]: group for group in data["vat_breakdown"]}
    assert groups["E"]["exemption_reason"] == REASON
    assert groups["AE"]["exemption_reason_code"] == "VATEX-EU-AE"
    assert groups["AE"]["exemption_reason"] == REVERSE_CHARGE_REASON
    assert "exemption_reason" not in groups["S"]
    assert groups["E"]["tax_amount"] == groups["AE"]["tax_amount"] == "0.00"


@pytest.mark.kosit
@pytest.mark.parametrize("category", ["E", "AE"])
def test_official_pure_exempt_and_reverse_charge(invoice, category):
    set_category(invoice, category)
    # Verify national seller tax registration is enough, with seller identification.
    invoice.supplier_vat_id = ""
    invoice.supplier_tax_id = "12/345/67890"
    invoice.supplier_identifier = "SELLER-1"
    invoice.save()
    finished = finalize_invoice(invoice)
    assert finished.total_amount == 100 and finished.tax_amount == 0
    root = etree.fromstring(finished.xml_content.encode())
    ns = {key: value for key, value in NS.items() if key}
    tax = root.find("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory", ns)
    assert tax.find("cbc:ID", ns).text == category
    assert tax.find("cbc:Percent", ns).text == "0.00"
    assert tax.find("cbc:TaxExemptionReason", ns).text == (
        REASON if category == "E" else REVERSE_CHARGE_REASON
    )
    line_tax = root.find("cac:InvoiceLine/cac:Item/cac:ClassifiedTaxCategory", ns)
    assert line_tax.find("cbc:TaxExemptionReason", ns) is None
    # Official rules independently reject a missing exemption reason / buyer VAT ID.
    if category == "E":
        tax.remove(tax.find("cbc:TaxExemptionReason", ns))
    else:
        buyer = root.find("cac:AccountingCustomerParty/cac:Party", ns)
        buyer.remove(buyer.find("cac:PartyTaxScheme", ns))
    with pytest.raises(ValidationError):
        validate_xml(etree.tostring(root))


@pytest.mark.kosit
@pytest.mark.parametrize("kind", ["380", "381", "384"])
def test_official_mixed_categories_xml_pdf_and_adjustment_copy(all_categories, kind):
    source = finalize_invoice(all_categories)
    if kind == "380":
        finished = source
    else:
        draft = create_adjustment(
            source,
            invoice_number=f"VAT-{kind}",
            invoice_date=date(2026, 9, 10),
            invoice_type=kind,
            adjustment_reason="Tax category review",
        )
        assert draft.tax_exemption_reason == REASON
        assert list(draft.line_items.values_list("tax_category", flat=True)) == [
            "S",
            "S",
            "S",
            "E",
            "AE",
        ]
        draft.payment_account = "DE02120300000000202051"
        draft.due_date = date(2026, 10, 10)
        draft.save()
        finished = finalize_invoice(draft)
    assert finished.total_amount == Decimal("180.55")
    root = etree.fromstring(finished.xml_content.encode())
    ns = {key: value for key, value in NS.items() if key}
    subtotals = root.findall("cac:TaxTotal/cac:TaxSubtotal", ns)
    assert [node.find("cac:TaxCategory/cbc:ID", ns).text for node in subtotals] == [
        "AE",
        "E",
        "S",
        "S",
    ]
    assert [node.find("cbc:TaxAmount", ns).text for node in subtotals] == [
        "0.00",
        "0.00",
        "1.41",
        "19.00",
    ]
    reader = PdfReader(BytesIO(bytes(finished.pdf_content)))
    text = " ".join(" ".join(page.extract_text() for page in reader.pages).split())
    for expected in [
        REASON,
        REVERSE_CHARGE_REASON,
        "Umsatzsteuerbefreit",
        "180,55 EUR",
        "19 %",
        "7 %",
    ]:
        assert expected in text
    assert finalize_invoice(finished).xml_content == finished.xml_content
    finished.tax_exemption_reason = "Changed"
    with pytest.raises(ValidationError, match="cannot be edited"):
        finished.save()
