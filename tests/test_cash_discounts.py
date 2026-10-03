"""Skonto: BR-DE-18 lines in the XML, the same terms in words on the PDF."""

import re
from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from pypdf import PdfReader

from django_xrechnung.models import XRechnungCashDiscount
from django_xrechnung.services import (
    create_adjustment,
    finalize_invoice,
    validate_invoice,
)
from django_xrechnung.snapshot import cash_discount_lines, freeze_invoice
from django_xrechnung.ubl import render_ubl
from tests.validation_helpers import accepted_validation

# The pattern BR-DE-18 applies to each line, as the pinned XRechnung rules state it.
SKONTO = re.compile(
    r"#(SKONTO)#TAGE=([0-9]+#PROZENT=[0-9]+\.[0-9]{2})(#BASISBETRAG=-?[0-9]+\.[0-9]{2})?#"
)


def discount(invoice, days, percentage, base_amount=None):
    return XRechnungCashDiscount.objects.create(
        invoice=invoice,
        days=days,
        percentage=Decimal(percentage),
        base_amount=None if base_amount is None else Decimal(base_amount),
    )


def lines_of(invoice):
    return list(invoice.line_items.all())


def snapshot(invoice):
    lines = lines_of(invoice)
    return freeze_invoice(invoice, lines, validate_invoice(invoice, lines))


def test_lines_follow_the_rule_and_end_with_a_line_break(invoice):
    discount(invoice, 14, "2")
    discount(invoice, 7, "3", base_amount="100")
    text = cash_discount_lines(invoice.cash_discounts.all())
    assert text == (
        "#SKONTO#TAGE=7#PROZENT=3.00#BASISBETRAG=100.00#\n"
        "#SKONTO#TAGE=14#PROZENT=2.00#\n"
    )
    assert all(SKONTO.fullmatch(line) for line in text.splitlines())


def test_xml_carries_the_lines_before_the_terms_and_the_pdf_text_does_not(invoice):
    invoice.payment_terms = "Zahlbar innerhalb von 30 Tagen."
    invoice.save()
    discount(invoice, 10, "2")
    frozen = snapshot(invoice)
    assert frozen.payment_terms_note == (
        "#SKONTO#TAGE=10#PROZENT=2.00#\nZahlbar innerhalb von 30 Tagen."
    )
    assert frozen.payment_terms == "Zahlbar innerhalb von 30 Tagen."
    assert "#SKONTO#TAGE=10#PROZENT=2.00#\n" in render_ubl(frozen).decode()


def test_snapshot_states_deadline_and_amounts(invoice):
    # The fixture invoice is EUR 100.00 net at 19 %: 119.00 payable.
    discount(invoice, 10, "2")
    discount(invoice, 20, "1.5", base_amount="100")
    first, second = snapshot(invoice).cash_discounts
    assert first.pay_by == date(2026, 9, 19)
    assert (first.amount, first.payable) == (Decimal("2.38"), Decimal("116.62"))
    assert (second.amount, second.payable) == (Decimal("1.50"), Decimal("117.50"))


def test_without_discounts_the_note_is_the_terms(invoice):
    invoice.payment_terms = "Netto 30 Tage"
    invoice.save()
    assert snapshot(invoice).payment_terms_note == "Netto 30 Tage"


@pytest.mark.parametrize("percentage", ["0", "100", "-1"])
def test_percentage_must_be_a_discount(invoice, percentage):
    with pytest.raises(ValidationError):
        discount(invoice, 10, percentage)


def test_zero_days_and_duplicate_days_are_refused(invoice):
    with pytest.raises(ValidationError):
        discount(invoice, 0, "2")
    discount(invoice, 10, "2")
    with pytest.raises(ValidationError):
        discount(invoice, 10, "3")


def test_base_amount_cannot_exceed_the_payable_amount(invoice):
    discount(invoice, 10, "2", base_amount="119.01")
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, lines_of(invoice))
    assert "cash_discount_10" in error.value.message_dict


def test_discount_period_must_end_by_the_due_date(invoice):
    # Invoice date 2026-09-09, due 2026-10-09: 30 days.
    discount(invoice, 30, "2")
    validate_invoice(invoice, lines_of(invoice))
    discount(invoice, 31, "1")
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, lines_of(invoice))
    assert list(error.value.message_dict) == ["cash_discount_31"]


@pytest.mark.parametrize(
    "terms",
    ["#Netto 30 Tage", "Zahlbar\n# sofort", "Rechnung #12 und #13", "#SKONTO#TAGE=10#PROZENT=2.00#"],
)
def test_hash_syntax_in_free_terms_is_refused_for_xrechnung(invoice, terms):
    invoice.payment_terms = terms
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, lines_of(invoice))
    assert "payment_terms" in error.value.message_dict


def test_a_single_hash_in_free_terms_is_harmless(invoice):
    invoice.payment_terms = "Bitte Rechnung #12 angeben."
    validate_invoice(invoice, lines_of(invoice))


def test_hash_in_free_terms_is_allowed_for_facturx(invoice):
    invoice.output_format = "facturx_cii"
    invoice.payment_terms = "Rechnung #12 und #13"
    validate_invoice(invoice, lines_of(invoice))


@pytest.fixture
def issue(monkeypatch):
    """Finalize without the validator or WeasyPrint; KoSIT coverage is below."""
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *args, **kw: b"pdf")
    return finalize_invoice


def test_finalized_discounts_are_locked(invoice, issue):
    discount(invoice, 10, "2")
    issue(invoice)
    row = invoice.cash_discounts.get()
    row.percentage = Decimal("3")
    with pytest.raises(ValidationError):
        row.save()
    with pytest.raises(ValidationError):
        row.delete()
    with pytest.raises(ValidationError):
        discount(invoice, 20, "1")


def test_a_correction_restates_the_discount(invoice, issue):
    discount(invoice, 10, "2", base_amount="100")
    source = issue(invoice)
    draft = create_adjustment(
        source,
        invoice_number="KOR-1",
        invoice_date=date(2026, 9, 10),
        invoice_type="384",
        adjustment_reason="Adresse korrigiert",
    )
    row = draft.cash_discounts.get()
    assert (row.days, row.percentage, row.base_amount) == (
        10,
        Decimal("2.00"),
        Decimal("100.00"),
    )


def test_a_credit_note_offers_no_discount(invoice, issue):
    discount(invoice, 10, "2", base_amount="100")
    source = issue(invoice)
    draft = create_adjustment(
        source,
        invoice_number="GUT-1",
        invoice_date=date(2026, 9, 10),
        invoice_type="381",
        adjustment_reason="Gutschrift",
    )
    assert not draft.cash_discounts.exists()
    discount(draft, 10, "2")
    with pytest.raises(ValidationError) as error:
        validate_invoice(draft, lines_of(draft))
    assert "cash_discounts" in error.value.message_dict


@pytest.mark.kosit
@pytest.mark.parametrize("output_format", ["xrechnung_ubl", "xrechnung_cii", "facturx_cii"])
def test_kosit_accepts_graded_discounts(invoice, output_format):
    if output_format != "xrechnung_ubl":
        pytest.importorskip("drafthorse")
    invoice.output_format = output_format
    invoice.payment_terms = "Zahlbar innerhalb von 30 Tagen."
    invoice.save()
    discount(invoice, 7, "3")
    discount(invoice, 14, "2", base_amount="100")
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert "#SKONTO#TAGE=7#PROZENT=3.00#\n" in finished.xml_content
    assert "#SKONTO#TAGE=14#PROZENT=2.00#BASISBETRAG=100.00#\n" in finished.xml_content
    pdf = PdfReader(BytesIO(bytes(finished.pdf_content)))
    text = " ".join(" ".join(page.extract_text() for page in pdf.pages).split())
    assert "Bei Zahlung bis 16.09.2026: 3.00 % Skonto (3.57 EUR), Zahlbetrag 115.43 EUR" in text
    assert "auf 100.00 EUR (2.00 EUR), Zahlbetrag 117.00 EUR" in text
    assert "#SKONTO" not in text


@pytest.mark.kosit
def test_kosit_accepts_a_discount_without_other_terms(invoice):
    discount(invoice, 10, "2")
    assert finalize_invoice(invoice).status == "finalized"
