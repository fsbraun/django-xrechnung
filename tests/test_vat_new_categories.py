"""Zero-rated, intra-community and export VAT categories (F-3.5, plan 8C.2).

Every rule asserted here was established by putting real documents through the
pinned validator and recording which rules they broke, because no reliable written
source for them was available. The rule IDs in the assertions are the validator's
own. See django_xrechnung.vat for the resulting table.
"""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from lxml import etree

from django_xrechnung.services import finalize_invoice, validate_invoice
from django_xrechnung.ubl import NS

pytestmark = pytest.mark.django_db

DELIVERY = {
    "delivery_street": "Hafenstraße 9",
    "delivery_postcode": "20457",
    "delivery_city": "Hamburg",
}


def lines_of(invoice):
    return list(invoice.line_items.prefetch_related("allowance_charges").all())


def as_category(invoice, category, *, reason="", buyer_vat="", delivery=False):
    line = invoice.line_items.get(position=1)
    line.tax_category = category
    line.tax_rate = Decimal("0")
    line.save()
    invoice.tax_exemption_reason = reason
    invoice.buyer_vat_id = buyer_vat
    if delivery:
        for name, value in DELIVERY.items():
            setattr(invoice, name, value)
    invoice.save()
    invoice.refresh_from_db()
    return invoice


def ubl_of(invoice):
    from django_xrechnung.ubl import render_ubl

    lines = lines_of(invoice)
    return etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))


# --- zero rated (Z) --------------------------------------------------------


def test_zero_rated_needs_no_reason(invoice):
    as_category(invoice, "Z")
    totals = validate_invoice(invoice, lines_of(invoice))
    assert totals.breakdown == (("Z", Decimal("0"), Decimal("100"), Decimal("0")),)
    assert invoice.tax_amount == 0


def test_zero_rated_must_not_carry_a_reason(invoice):
    """BR-Z-10. The trap: Z looks exempt but a reason makes the document invalid."""
    as_category(invoice, "Z", reason="Irgendein Grund")
    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, lines_of(invoice))
    assert "tax_exemption_reason" in exc.value.message_dict


def test_a_zero_rated_breakdown_never_emits_an_exemption_reason(invoice):
    """Even a reason left on the invoice for other lines must not reach a Z group."""
    line = invoice.line_items.get(position=1)
    line.tax_category = "Z"
    line.tax_rate = Decimal("0")
    line.save()
    from django_xrechnung.models import XRechnungLineItem

    XRechnungLineItem.objects.create(
        invoice=invoice, position=2, description="Befreit", quantity=Decimal("1"),
        unit_price=Decimal("50"), tax_category="E", tax_rate=Decimal("0"),
    )
    invoice.tax_exemption_reason = "Nur für die befreite Position"
    invoice.save()
    invoice.refresh_from_db()
    root = ubl_of(invoice)
    for subtotal in root.findall("cac:TaxTotal/cac:TaxSubtotal", NS):
        category = subtotal.find("cac:TaxCategory/cbc:ID", NS).text
        reason = subtotal.find("cac:TaxCategory/cbc:TaxExemptionReason", NS)
        if category == "Z":
            assert reason is None
        elif category == "E":
            assert reason is not None


# --- intra-community (K) ---------------------------------------------------


def test_intra_community_needs_buyer_vat_and_a_delivery_address(invoice):
    as_category(invoice, "K", reason="Innergemeinschaftliche Lieferung")
    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, lines_of(invoice))
    # BR-IC-02 and BR-IC-12 respectively.
    assert "buyer_vat_id" in exc.value.message_dict
    assert "delivery_city" in exc.value.message_dict


def test_intra_community_with_everything_is_accepted(invoice):
    as_category(
        invoice, "K", reason="Innergemeinschaftliche Lieferung",
        buyer_vat="DE987654321", delivery=True,
    )
    totals = validate_invoice(invoice, lines_of(invoice))
    assert totals.breakdown == (("K", Decimal("0"), Decimal("100"), Decimal("0")),)


def test_intra_community_carries_its_vatex_code(invoice):
    as_category(
        invoice, "K", reason="Innergemeinschaftliche Lieferung",
        buyer_vat="DE987654321", delivery=True,
    )
    category = ubl_of(invoice).find("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory", NS)
    assert category.find("cbc:TaxExemptionReasonCode", NS).text == "VATEX-EU-IC"
    assert (
        category.find("cbc:TaxExemptionReason", NS).text
        == "Innergemeinschaftliche Lieferung"
    )


# --- export (G) ------------------------------------------------------------


def test_export_without_a_reason_states_the_directive(invoice):
    """K and G carry a code and a standard notice, so a reason is optional."""
    as_category(invoice, "G")
    validate_invoice(invoice, lines_of(invoice))
    category = ubl_of(invoice).find("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory", NS)
    assert category.find("cbc:TaxExemptionReasonCode", NS).text == "VATEX-EU-G"
    assert category.find("cbc:TaxExemptionReason", NS).text == (
        "Steuerfreie Ausfuhrlieferung (Art. 146 MwStSystRL)"
    )


def test_export_with_a_reason_is_accepted_and_coded(invoice):
    as_category(invoice, "G", reason="Ausfuhrlieferung nach Drittland")
    totals = validate_invoice(invoice, lines_of(invoice))
    assert totals.breakdown == (("G", Decimal("0"), Decimal("100"), Decimal("0")),)
    category = ubl_of(invoice).find("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory", NS)
    assert category.find("cbc:TaxExemptionReasonCode", NS).text == "VATEX-EU-G"


# --- rates and mixtures ----------------------------------------------------


@pytest.mark.parametrize("category", ["Z", "K", "G"])
def test_a_nonzero_rate_is_refused_for_every_untaxed_category(invoice, category):
    line = invoice.line_items.get(position=1)
    line.tax_category = category
    line.tax_rate = Decimal("19")
    line.save()
    invoice.refresh_from_db()
    with pytest.raises(ValidationError, match="zero VAT rate"):
        validate_invoice(invoice, lines_of(invoice))


def test_outside_scope_is_offered_but_refused_by_xrechnung(invoice):
    """O is impossible in XRechnung, so its profile refuses it.

    BR-DE-14 requires BT-119 on every breakdown; BR-O-10 forbids it for O. The
    validator rejects the document either way, so there is no O XRechnung to
    issue. Other profiles accept O; see tests/test_eu_vat.py.
    """
    from django_xrechnung.models import XRechnungLineItem

    codes = {
        value for value, _label in XRechnungLineItem._meta.get_field("tax_category").choices
    }
    assert codes == {"S", "Z", "E", "AE", "K", "G", "O"}
    as_category(invoice, "O")
    invoice.supplier_identifier = "SELLER-1"
    invoice.save()
    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, lines_of(invoice))
    assert "BR-DE-14" in str(exc.value.message_dict["line_items"])


def test_every_supported_category_can_share_one_invoice(invoice):
    """The validator accepts all six together, with one shared reason."""
    from django_xrechnung.models import XRechnungLineItem

    for position, category in [(2, "Z"), (3, "E"), (4, "AE"), (5, "K"), (6, "G")]:
        XRechnungLineItem.objects.create(
            invoice=invoice, position=position, description=f"{category} Position",
            quantity=Decimal("1"), unit_price=Decimal("10"),
            tax_category=category, tax_rate=Decimal("0"),
        )
    invoice.tax_exemption_reason = "Sammelbegründung"
    invoice.buyer_vat_id = "DE987654321"
    for name, value in DELIVERY.items():
        setattr(invoice, name, value)
    invoice.save()
    invoice.refresh_from_db()
    totals = validate_invoice(invoice, lines_of(invoice))
    assert {row[0] for row in totals.breakdown} == {"S", "Z", "E", "AE", "K", "G"}
    assert totals.tax == Decimal("19.00")  # only the standard-rated line is taxed


# --- the official validator -------------------------------------------------


@pytest.mark.kosit
@pytest.mark.parametrize(
    ("category", "extra"),
    [
        ("Z", {}),
        ("G", {"reason": "Ausfuhrlieferung nach Drittland"}),
        ("K", {
            "reason": "Innergemeinschaftliche Lieferung",
            "buyer_vat": "DE987654321",
            "delivery": True,
        }),
    ],
)
@pytest.mark.parametrize("syntax", ["ubl", "cii"])
def test_kosit_accepts_each_new_category(invoice, category, extra, syntax):
    if syntax == "cii":
        pytest.importorskip("drafthorse")
    invoice.xml_syntax = syntax
    invoice.save()
    as_category(invoice, category, **extra)
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert finished.tax_amount == 0


@pytest.mark.kosit
def test_kosit_accepts_all_six_categories_on_one_invoice(invoice):
    from django_xrechnung.models import XRechnungLineItem

    for position, category in [(2, "Z"), (3, "E"), (4, "AE"), (5, "K"), (6, "G")]:
        XRechnungLineItem.objects.create(
            invoice=invoice, position=position, description=f"{category} Position",
            quantity=Decimal("1"), unit_price=Decimal("10"),
            tax_category=category, tax_rate=Decimal("0"),
        )
    invoice.tax_exemption_reason = "Sammelbegründung"
    invoice.buyer_vat_id = "DE987654321"
    for name, value in DELIVERY.items():
        setattr(invoice, name, value)
    invoice.save()
    invoice.refresh_from_db()
    assert finalize_invoice(invoice).status == "finalized"
