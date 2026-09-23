"""Line-level allowances and charges: BG-27 and BG-28 (F-3.1, plan 8A.1)."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from lxml import etree

from django_xrechnung.models import XRechnungLineAllowanceCharge, XRechnungLineItem
from django_xrechnung.services import finalize_invoice, validate_invoice
from django_xrechnung.ubl import NS
from django_xrechnung.validation import validate_xml

pytestmark = pytest.mark.django_db


def add(line, **overrides):
    values = {"line": line, "amount": Decimal("10.00"), "reason": "Treuerabatt"}
    values.update(overrides)
    return XRechnungLineAllowanceCharge.objects.create(**values)


def lines_of(invoice):
    return list(invoice.line_items.prefetch_related("allowance_charges").all())


# --- calculation -----------------------------------------------------------


def test_allowance_reduces_line_net_and_invoice_totals(invoice):
    # The fixture line is 2 × 50.00 = 100.00 at 19%.
    add(invoice.line_items.get(position=1), amount=Decimal("10.00"))
    invoice.refresh_from_db()
    line = invoice.line_items.get(position=1)
    assert line.line_total == Decimal("90.00")
    assert (invoice.net_amount, invoice.tax_amount, invoice.total_amount) == (
        Decimal("90.00"),
        Decimal("17.10"),
        Decimal("107.10"),
    )


def test_charge_increases_line_net_and_invoice_totals(invoice):
    add(invoice.line_items.get(position=1), is_charge=True, amount=Decimal("25.00"))
    invoice.refresh_from_db()
    assert invoice.line_items.get(position=1).line_total == Decimal("125.00")
    assert (invoice.net_amount, invoice.tax_amount, invoice.total_amount) == (
        Decimal("125.00"),
        Decimal("23.75"),
        Decimal("148.75"),
    )


def test_allowances_and_charges_combine_on_one_line(invoice):
    line = invoice.line_items.get(position=1)
    add(line, amount=Decimal("15.00"))
    add(line, is_charge=True, amount=Decimal("5.00"), reason="Eilzuschlag")
    invoice.refresh_from_db()
    assert invoice.line_items.get(position=1).line_total == Decimal("90.00")
    assert invoice.net_amount == Decimal("90.00")


def test_vat_breakdown_uses_the_adjusted_line_net(mixed_invoice):
    # 19% line is 100.00, the two 7% lines are 10.05 each.
    add(mixed_invoice.line_items.get(position=1), amount=Decimal("20.00"))
    add(mixed_invoice.line_items.get(position=2), amount=Decimal("0.05"))
    mixed_invoice.refresh_from_db()
    totals = validate_invoice(mixed_invoice, lines_of(mixed_invoice))
    assert totals.breakdown == (
        ("S", Decimal("7"), Decimal("20.05"), Decimal("1.40")),
        ("S", Decimal("19"), Decimal("80.00"), Decimal("15.20")),
    )
    assert totals.payable == Decimal("116.65")


def test_totals_follow_when_an_allowance_is_edited_then_removed(invoice):
    row = add(invoice.line_items.get(position=1), amount=Decimal("10.00"))
    row.amount = Decimal("30.00")
    row.save()
    invoice.refresh_from_db()
    assert invoice.net_amount == Decimal("70.00")
    row.delete()
    invoice.refresh_from_db()
    assert invoice.net_amount == Decimal("100.00")
    assert invoice.line_items.get(position=1).line_total == Decimal("100.00")


def test_editing_the_line_keeps_its_allowances(invoice):
    line = invoice.line_items.get(position=1)
    add(line, amount=Decimal("10.00"))
    line.refresh_from_db()
    line.quantity = Decimal("4.000")
    line.save()
    invoice.refresh_from_db()
    # 4 × 50.00 − 10.00, so the allowance survives an unrelated edit to the line.
    assert invoice.line_items.get(position=1).line_total == Decimal("190.00")
    assert invoice.net_amount == Decimal("190.00")


def test_deleting_the_line_removes_its_allowances(invoice):
    line = XRechnungLineItem.objects.create(
        invoice=invoice, position=2, description="Zweite Position", unit_price=Decimal("5")
    )
    add(line, amount=Decimal("1.00"))
    line.refresh_from_db()
    line.delete()
    invoice.refresh_from_db()
    assert XRechnungLineAllowanceCharge.objects.count() == 0
    assert invoice.net_amount == Decimal("100.00")


# --- validation ------------------------------------------------------------


def test_reason_or_reason_code_is_required(invoice):
    with pytest.raises(ValidationError) as exc:
        add(invoice.line_items.get(position=1), reason="", reason_code="")
    assert "reason" in exc.value.message_dict


def test_reason_code_alone_is_accepted(invoice):
    add(invoice.line_items.get(position=1), reason="", reason_code="95")
    invoice.refresh_from_db()
    assert invoice.net_amount == Decimal("90.00")


def test_percentage_requires_a_base_amount(invoice):
    with pytest.raises(ValidationError) as exc:
        add(invoice.line_items.get(position=1), percentage=Decimal("10"))
    assert "base_amount" in exc.value.message_dict


def test_inconsistent_base_percentage_and_amount_is_rejected(invoice):
    with pytest.raises(ValidationError) as exc:
        add(
            invoice.line_items.get(position=1),
            amount=Decimal("15.00"),
            base_amount=Decimal("100.00"),
            percentage=Decimal("10"),
        )
    assert "amount" in exc.value.message_dict


def test_consistent_base_percentage_and_amount_is_accepted(invoice):
    add(
        invoice.line_items.get(position=1),
        amount=Decimal("10.00"),
        base_amount=Decimal("100.00"),
        percentage=Decimal("10"),
    )
    invoice.refresh_from_db()
    assert invoice.net_amount == Decimal("90.00")


def test_negative_amount_is_rejected(invoice):
    with pytest.raises(ValidationError):
        add(invoice.line_items.get(position=1), amount=Decimal("-5.00"))


def test_allowance_exceeding_the_line_is_refused_at_finalization(invoice):
    add(invoice.line_items.get(position=1), amount=Decimal("150.00"))
    invoice.refresh_from_db()
    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, lines_of(invoice))
    assert any("negative" in message for message in exc.value.messages)


def test_finalized_invoices_refuse_new_allowances(invoice, monkeypatch):
    from tests.validation_helpers import accepted_validation

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    with pytest.raises(ValidationError):
        add(invoice.line_items.get(position=1), amount=Decimal("1.00"))


def test_finalized_invoices_refuse_allowance_deletion(invoice, monkeypatch):
    from tests.validation_helpers import accepted_validation

    row = add(invoice.line_items.get(position=1), amount=Decimal("10.00"))
    invoice.refresh_from_db()
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    with pytest.raises(ValidationError):
        row.delete()


def test_totals_are_the_same_from_a_frozen_snapshot(invoice):
    """A snapshot line carries its allowances as a tuple, not a manager.

    Recalculating from one must give the same answer as recalculating from the
    models, or a frozen document could be totalled differently from the draft it
    was frozen from.
    """
    from django_xrechnung.services import calculate_totals
    from django_xrechnung.snapshot import freeze_invoice

    line = invoice.line_items.get(position=1)
    add(line, amount=Decimal("10.00"))
    add(line, is_charge=True, amount=Decimal("5.00"), reason="Eilzuschlag")
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    totals = validate_invoice(invoice, lines)
    snapshot = freeze_invoice(invoice, lines, totals)
    assert calculate_totals(snapshot.lines) == totals
    assert totals.net == Decimal("95.00")


# --- serialization ---------------------------------------------------------


def test_ubl_emits_the_allowance_before_the_item(invoice):
    from django_xrechnung.ubl import render_ubl

    add(
        invoice.line_items.get(position=1),
        amount=Decimal("10.00"),
        base_amount=Decimal("100.00"),
        percentage=Decimal("10"),
        reason="Treuerabatt",
        reason_code="95",
    )
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    root = etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))
    line = root.find("cac:InvoiceLine", NS)
    children = [etree.QName(child).localname for child in line]
    assert children.index("AllowanceCharge") < children.index("Item")
    node = line.find("cac:AllowanceCharge", NS)
    assert node.find("cbc:ChargeIndicator", NS).text == "false"
    assert node.find("cbc:AllowanceChargeReason", NS).text == "Treuerabatt"
    assert node.find("cbc:AllowanceChargeReasonCode", NS).text == "95"
    assert node.find("cbc:MultiplierFactorNumeric", NS).text == "10.00"
    assert node.find("cbc:Amount", NS).text == "10.00"
    assert node.find("cbc:BaseAmount", NS).text == "100.00"
    assert line.find("cbc:LineExtensionAmount", NS).text == "90.00"


def test_ubl_marks_a_charge_with_a_true_indicator(invoice):
    from django_xrechnung.ubl import render_ubl

    add(invoice.line_items.get(position=1), is_charge=True, reason="Eilzuschlag")
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    root = etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))
    node = root.find("cac:InvoiceLine/cac:AllowanceCharge", NS)
    assert node.find("cbc:ChargeIndicator", NS).text == "true"


def test_cii_emits_the_same_allowance(invoice):
    pytest.importorskip("drafthorse")
    from django_xrechnung.cii import render_cii

    invoice.xml_syntax = "cii"
    invoice.save(update_fields=["xml_syntax"])
    add(invoice.line_items.get(position=1), amount=Decimal("10.00"), reason="Treuerabatt")
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    xml = render_cii(invoice, lines, validate_invoice(invoice, lines))
    root = etree.fromstring(xml)
    ram = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
    node = root.find(f".//{{{ram}}}SpecifiedTradeAllowanceCharge")
    assert node is not None
    assert node.find(f"{{{ram}}}ChargeIndicator/") is not None
    assert node.find(f"{{{ram}}}ActualAmount").text == "10.00"
    assert node.find(f"{{{ram}}}Reason").text == "Treuerabatt"


def test_pdf_shows_the_allowance(invoice):
    pytest.importorskip("weasyprint")
    from io import BytesIO

    from pypdf import PdfReader

    from django_xrechnung.pdf import render_pdf

    add(invoice.line_items.get(position=1), amount=Decimal("10.00"), reason="Treuerabatt")
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    pdf = render_pdf(invoice, lines, validate_invoice(invoice, lines))
    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    assert "Treuerabatt" in text
    assert "90,00" in text or "90.00" in text


# --- adjustments and the API -----------------------------------------------


def test_credit_note_copies_the_allowances(invoice, monkeypatch):
    from django_xrechnung.services import create_adjustment
    from tests.validation_helpers import accepted_validation

    add(invoice.line_items.get(position=1), amount=Decimal("10.00"), reason="Treuerabatt")
    invoice.refresh_from_db()
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    credit = create_adjustment(
        invoice,
        invoice_number="CN-1",
        invoice_date=invoice.invoice_date,
        invoice_type="381",
        adjustment_reason="Rabatt nachträglich gewährt",
    )
    copied = credit.line_items.get(position=1).allowance_charges.get()
    assert (copied.amount, copied.reason, copied.is_charge) == (
        Decimal("10.00"),
        "Treuerabatt",
        False,
    )
    assert credit.net_amount == Decimal("90.00")


def test_detail_page_lists_allowances(client, accountant, invoice):
    from django.urls import reverse

    add(
        invoice.line_items.get(position=1),
        amount=Decimal("10.00"),
        base_amount=Decimal("100.00"),
        percentage=Decimal("10"),
        reason="Treuerabatt",
    )
    client.force_login(accountant)
    response = client.get(
        reverse("django_xrechnung:invoice_detail", kwargs={"pk": invoice.pk})
    )
    assert response.status_code == 200
    body = response.content.decode()
    assert "Treuerabatt" in body
    assert "10.00" in body


def test_json_detail_includes_allowances(client, accountant, invoice):
    from django.urls import reverse

    add(invoice.line_items.get(position=1), amount=Decimal("10.00"), reason="Treuerabatt")
    client.force_login(accountant)
    response = client.get(reverse("django_xrechnung:api_invoice_detail", kwargs={"pk": invoice.pk}))
    assert response.status_code == 200
    rows = response.json()["line_items"][0]["allowance_charges"]
    assert rows == [
        {
            "is_charge": False,
            "amount": "10.00",
            "base_amount": None,
            "percentage": None,
            "reason": "Treuerabatt",
            "reason_code": "",
        }
    ]


@pytest.mark.kosit
def test_kosit_accepts_line_allowances_and_charges(invoice):
    line = invoice.line_items.get(position=1)
    add(line, amount=Decimal("10.00"), reason="Treuerabatt", reason_code="95")
    add(line, is_charge=True, amount=Decimal("5.00"), reason="Eilzuschlag", reason_code="ZZZ")
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    from django_xrechnung.ubl import render_ubl

    xml = render_ubl(invoice, lines, validate_invoice(invoice, lines))
    validate_xml(xml)


@pytest.mark.kosit
@pytest.mark.parametrize("syntax", ["ubl", "cii"])
def test_kosit_accepts_a_finalized_invoice_with_allowances(invoice, syntax):
    """The whole issuance path, in both syntaxes, against the official validator."""
    if syntax == "cii":
        pytest.importorskip("drafthorse")
    invoice.xml_syntax = syntax
    invoice.save(update_fields=["xml_syntax"])
    line = invoice.line_items.get(position=1)
    add(line, amount=Decimal("10.00"), reason="Treuerabatt", reason_code="95")
    add(line, is_charge=True, amount=Decimal("5.00"), reason="Eilzuschlag")
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert finished.net_amount == Decimal("95.00")
    assert "Treuerabatt" in finished.xml_content
