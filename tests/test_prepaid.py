"""Prepaid and rounding amounts: BT-113 and BT-114 (F-3.6, plan 8A.2)."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from lxml import etree

from django_xrechnung.services import (
    calculate_totals,
    finalize_invoice,
    validate_invoice,
)
from django_xrechnung.ubl import NS

pytestmark = pytest.mark.django_db

RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"


def lines_of(invoice):
    return list(invoice.line_items.prefetch_related("allowance_charges").all())


# --- calculation -----------------------------------------------------------


def test_prepaid_reduces_what_is_left_to_pay_but_not_the_vat(invoice):
    # The fixture is 2 x 50.00 at 19%: net 100.00, VAT 19.00, gross 119.00.
    invoice.prepaid_amount = Decimal("19.00")
    invoice.save()
    invoice.refresh_from_db()
    totals = validate_invoice(invoice, lines_of(invoice))
    assert (totals.net, totals.tax, totals.tax_inclusive) == (
        Decimal("100.00"),
        Decimal("19.00"),
        Decimal("119.00"),
    )
    assert totals.payable == Decimal("100.00")
    # Paying early does not change what is owed in tax.
    assert totals.breakdown == (("S", Decimal("19"), Decimal("100.00"), Decimal("19.00")),)
    assert invoice.total_amount == Decimal("100.00")
    assert invoice.tax_amount == Decimal("19.00")


@pytest.mark.parametrize(
    ("rounding", "expected"),
    [(Decimal("0.00"), Decimal("119.00")), (Decimal("-0.50"), Decimal("118.50")),
     (Decimal("0.25"), Decimal("119.25"))],
)
def test_rounding_is_signed(invoice, rounding, expected):
    invoice.rounding_amount = rounding
    invoice.save()
    invoice.refresh_from_db()
    assert invoice.total_amount == expected


def test_prepaid_and_rounding_combine(invoice):
    invoice.prepaid_amount = Decimal("19.00")
    invoice.rounding_amount = Decimal("-0.40")
    invoice.save()
    invoice.refresh_from_db()
    # 119.00 - 19.00 - 0.40
    assert invoice.total_amount == Decimal("99.60")


def test_totals_default_to_the_old_answer_without_either(invoice):
    """A caller holding only lines still gets what it always got."""
    lines = lines_of(invoice)
    totals = calculate_totals(lines)
    assert totals.payable == totals.tax_inclusive == Decimal("119.00")
    assert (totals.prepaid, totals.rounding) == (Decimal("0"), Decimal("0"))


def test_editing_a_line_keeps_the_prepaid_amount(invoice):
    invoice.prepaid_amount = Decimal("19.00")
    invoice.save()
    line = invoice.line_items.get(position=1)
    line.quantity = Decimal("4.000")
    line.save()
    invoice.refresh_from_db()
    # 200.00 net + 38.00 VAT - 19.00 prepaid
    assert invoice.total_amount == Decimal("219.00")
    assert invoice.prepaid_amount == Decimal("19.00")


# --- limits ----------------------------------------------------------------


def test_prepaid_cannot_exceed_the_gross_total(invoice):
    invoice.prepaid_amount = Decimal("200.00")
    invoice.save()
    invoice.refresh_from_db()
    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, lines_of(invoice))
    assert "prepaid_amount" in exc.value.message_dict


def test_paying_the_whole_invoice_leaves_nothing_payable_and_is_refused(invoice):
    invoice.prepaid_amount = Decimal("119.00")
    invoice.save()
    invoice.refresh_from_db()
    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, lines_of(invoice))
    assert "total_amount_positive" in exc.value.message_dict


def test_negative_prepaid_is_rejected(invoice):
    invoice.prepaid_amount = Decimal("-1.00")
    with pytest.raises(ValidationError):
        invoice.full_clean()


@pytest.mark.parametrize("value", [Decimal("1.00"), Decimal("-1.00")])
def test_rounding_beyond_one_unit_is_rejected(invoice, value):
    """BT-114 rounds to a whole unit, so a whole unit or more is not rounding."""
    invoice.rounding_amount = value
    with pytest.raises(ValidationError):
        invoice.full_clean()


# --- serialization ---------------------------------------------------------


def test_ubl_separates_the_gross_total_from_the_amount_due(invoice):
    from django_xrechnung.ubl import render_ubl

    invoice.prepaid_amount = Decimal("19.00")
    invoice.rounding_amount = Decimal("-0.40")
    invoice.save()
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    root = etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))
    total = root.find("cac:LegalMonetaryTotal", NS)
    assert total.find("cbc:TaxInclusiveAmount", NS).text == "119.00"
    assert total.find("cbc:PrepaidAmount", NS).text == "19.00"
    assert total.find("cbc:PayableRoundingAmount", NS).text == "-0.40"
    assert total.find("cbc:PayableAmount", NS).text == "99.60"
    # UBL fixes the order of these elements.
    names = [etree.QName(child).localname for child in total]
    assert names == [
        "LineExtensionAmount",
        "TaxExclusiveAmount",
        "TaxInclusiveAmount",
        "PrepaidAmount",
        "PayableRoundingAmount",
        "PayableAmount",
    ]


def test_ubl_omits_both_when_there_is_nothing_to_report(invoice):
    from django_xrechnung.ubl import render_ubl

    lines = lines_of(invoice)
    root = etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))
    total = root.find("cac:LegalMonetaryTotal", NS)
    assert total.find("cbc:PrepaidAmount", NS) is None
    assert total.find("cbc:PayableRoundingAmount", NS) is None
    assert total.find("cbc:TaxInclusiveAmount", NS).text == "119.00"
    assert total.find("cbc:PayableAmount", NS).text == "119.00"


def test_cii_separates_the_gross_total_from_the_amount_due(invoice):
    pytest.importorskip("drafthorse")
    from django_xrechnung.cii import render_cii

    invoice.xml_syntax = "cii"
    invoice.prepaid_amount = Decimal("19.00")
    invoice.save()
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    root = etree.fromstring(render_cii(invoice, lines, validate_invoice(invoice, lines)))
    summation = root.find(f".//{{{RAM}}}SpecifiedTradeSettlementHeaderMonetarySummation")
    assert summation.find(f"{{{RAM}}}GrandTotalAmount").text == "119.00"
    assert summation.find(f"{{{RAM}}}TotalPrepaidAmount").text == "19.00"
    assert summation.find(f"{{{RAM}}}DuePayableAmount").text == "100.00"


def test_pdf_shows_what_was_already_paid(invoice):
    pytest.importorskip("weasyprint")
    from io import BytesIO

    from pypdf import PdfReader

    from django_xrechnung.pdf import render_pdf

    invoice.prepaid_amount = Decimal("19.00")
    invoice.save()
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    pdf = render_pdf(invoice, lines, validate_invoice(invoice, lines))
    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    assert "Bereits gezahlt" in text
    assert "100,00" in text or "100.00" in text


def test_json_reports_both_amounts(client, accountant, invoice):
    from django.urls import reverse

    invoice.prepaid_amount = Decimal("19.00")
    invoice.rounding_amount = Decimal("-0.40")
    invoice.save()
    client.force_login(accountant)
    response = client.get(
        reverse("django_xrechnung:api_invoice_detail", kwargs={"pk": invoice.pk})
    )
    data = response.json()
    assert data["prepaid_amount"] == "19.00"
    assert data["rounding_amount"] == "-0.40"
    assert data["total_amount"] == "99.60"


# --- the official validator ------------------------------------------------


@pytest.mark.kosit
@pytest.mark.parametrize("syntax", ["ubl", "cii"])
def test_kosit_accepts_a_prepaid_invoice(invoice, syntax):
    if syntax == "cii":
        pytest.importorskip("drafthorse")
    invoice.xml_syntax = syntax
    invoice.prepaid_amount = Decimal("19.00")
    invoice.rounding_amount = Decimal("-0.40")
    invoice.save()
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert finished.total_amount == Decimal("99.60")


# --- instalments -----------------------------------------------------------


def instalment(invoice, day, amount, note=""):
    from datetime import date

    from django_xrechnung.models import XRechnungInstalment

    return XRechnungInstalment.objects.create(
        invoice=invoice, due_date=date(2026, 10, day), amount=Decimal(amount), note=note
    )


def test_a_schedule_must_add_up_to_what_is_payable(invoice):
    instalment(invoice, 9, "59.50")
    instalment(invoice, 23, "50.00")  # 109.50, not 119.00
    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, lines_of(invoice))
    assert "instalments" in exc.value.message_dict


def test_a_schedule_that_adds_up_is_accepted(invoice):
    instalment(invoice, 9, "59.50")
    instalment(invoice, 23, "59.50")
    totals = validate_invoice(invoice, lines_of(invoice))
    assert totals.payable == Decimal("119.00")


def test_a_schedule_must_match_the_amount_due_not_the_gross(invoice):
    """With a prepaid amount the schedule divides what is left, not the total."""
    invoice.prepaid_amount = Decimal("19.00")
    invoice.save()
    invoice.refresh_from_db()
    instalment(invoice, 9, "50.00")
    instalment(invoice, 23, "50.00")
    assert validate_invoice(invoice, lines_of(invoice)).payable == Decimal("100.00")


def test_the_schedule_reaches_the_document_as_payment_terms(invoice):
    from django_xrechnung.snapshot import freeze_invoice

    invoice.payment_terms = "Zahlbar ohne Abzug."
    invoice.save()
    instalment(invoice, 9, "59.50", note="Anzahlung")
    instalment(invoice, 23, "59.50")
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    snapshot = freeze_invoice(invoice, lines, validate_invoice(invoice, lines))
    terms = snapshot.payment_terms
    # The caller's own terms are kept, and the schedule is added to them.
    assert terms.startswith("Zahlbar ohne Abzug.")
    assert "2026-10-09: 59.50 (Anzahlung)" in terms
    assert "2026-10-23: 59.50" in terms


def test_an_invoice_without_instalments_keeps_its_terms_untouched(invoice):
    from django_xrechnung.snapshot import freeze_invoice

    invoice.payment_terms = "Zahlbar ohne Abzug."
    invoice.save()
    lines = lines_of(invoice)
    snapshot = freeze_invoice(invoice, lines, validate_invoice(invoice, lines))
    assert snapshot.payment_terms == "Zahlbar ohne Abzug."


def test_instalments_are_not_emitted_as_structured_xml(invoice):
    """EN 16931 has no instalment elements, and the validator says so.

    The pinned validator answers UBL-CR-459 and UBL-CR-463 for PaymentTerms Amount
    and PaymentDueDate, so a schedule travels as BT-20 text instead. This test
    fails if someone later "improves" the binding by emitting them.
    """
    from django_xrechnung.ubl import render_ubl

    instalment(invoice, 9, "59.50")
    instalment(invoice, 23, "59.50")
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    root = etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))
    terms = root.find("cac:PaymentTerms", NS)
    assert terms.find("cbc:Amount", NS) is None
    assert terms.find("cbc:PaymentDueDate", NS) is None
    assert "2026-10-09: 59.50" in terms.find("cbc:Note", NS).text


def test_finalized_invoices_refuse_schedule_changes(invoice, monkeypatch):
    from tests.validation_helpers import accepted_validation

    instalment(invoice, 9, "119.00")
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    with pytest.raises(ValidationError):
        instalment(invoice, 23, "1.00")


@pytest.mark.kosit
def test_kosit_accepts_an_invoice_with_a_schedule(invoice):
    instalment(invoice, 9, "59.50")
    instalment(invoice, 23, "59.50")
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert "Zahlungsplan" in finished.xml_content
