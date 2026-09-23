"""Direct debit and card payment: BG-18, BG-19 (F-3.9, plan 8B.2)."""

import pytest
from django.core.exceptions import ValidationError
from lxml import etree

from django_xrechnung.services import finalize_invoice, validate_invoice
from django_xrechnung.ubl import NS

pytestmark = pytest.mark.django_db

RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
DEBITED = "DE89370400440532013000"


def lines_of(invoice):
    return list(invoice.line_items.prefetch_related("allowance_charges").all())


def ubl_of(invoice):
    from django_xrechnung.ubl import render_ubl

    lines = lines_of(invoice)
    return etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))


def as_direct_debit(invoice, **overrides):
    values = {
        "payment_means_code": "59",
        "mandate_reference": "MANDAT-2026-1",
        "creditor_identifier": "DE98ZZZ09999999999",
        "debited_account": DEBITED,
    }
    values.update(overrides)
    for name, value in values.items():
        setattr(invoice, name, value)
    invoice.save()
    invoice.refresh_from_db()
    return invoice


def as_card(invoice, **overrides):
    values = {
        "payment_means_code": "48",
        "card_account_number": "1234",
        "card_holder_name": "E. Müller",
    }
    values.update(overrides)
    for name, value in values.items():
        setattr(invoice, name, value)
    invoice.save()
    invoice.refresh_from_db()
    return invoice


# --- direct debit ----------------------------------------------------------


def test_direct_debit_writes_the_mandate_and_debited_account(invoice):
    as_direct_debit(invoice)
    root = ubl_of(invoice)
    means = root.find("cac:PaymentMeans", NS)
    assert means.find("cbc:PaymentMeansCode", NS).text == "59"
    assert means.find("cac:PaymentMandate/cbc:ID", NS).text == "MANDAT-2026-1"
    assert (
        means.find("cac:PaymentMandate/cac:PayerFinancialAccount/cbc:ID", NS).text
        == DEBITED
    )
    # A direct debit names no account to pay into.
    assert means.find("cac:PayeeFinancialAccount", NS) is None


def test_the_creditor_identifier_rides_on_the_seller_party(invoice):
    """BT-90 has no element of its own; it is a seller ID with schemeID SEPA."""
    as_direct_debit(invoice)
    root = ubl_of(invoice)
    ids = root.findall(
        "cac:AccountingSupplierParty/cac:Party/cac:PartyIdentification/cbc:ID", NS
    )
    sepa = [node for node in ids if node.get("schemeID") == "SEPA"]
    assert [node.text for node in sepa] == ["DE98ZZZ09999999999"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mandate_reference", ""),
        ("creditor_identifier", ""),
        ("debited_account", ""),
        ("debited_account", "DE00000000000000000000"),
    ],
)
def test_incomplete_direct_debit_details_are_refused(invoice, field, value):
    as_direct_debit(invoice, **{field: value})
    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, lines_of(invoice))
    assert field in exc.value.message_dict


def test_direct_debit_does_not_require_a_transfer_account(invoice):
    """An invoice paid by debit names no account to transfer into."""
    as_direct_debit(invoice, payment_account="")
    assert validate_invoice(invoice, lines_of(invoice)) is not None


# --- card ------------------------------------------------------------------


def test_card_payment_writes_the_masked_number(invoice):
    as_card(invoice)
    card = ubl_of(invoice).find("cac:PaymentMeans/cac:CardAccount", NS)
    assert card.find("cbc:PrimaryAccountNumberID", NS).text == "1234"
    assert card.find("cbc:HolderName", NS).text == "E. Müller"


@pytest.mark.parametrize(
    "number", ["4111111111111111", "4111 1111 1111 1111", "4111-1111-1111-1111"]
)
def test_a_full_card_number_is_refused_before_it_is_stored(invoice, number):
    """Not merely at finalization: a full PAN must never reach the database."""
    invoice.payment_means_code = "48"
    invoice.card_account_number = number
    with pytest.raises(ValidationError) as exc:
        invoice.full_clean()
    assert "card_account_number" in exc.value.message_dict


def test_a_masked_number_with_stars_is_accepted(invoice):
    as_card(invoice, card_account_number="************1234")
    assert invoice.card_account_number == "************1234"


def test_a_card_payment_needs_a_number(invoice):
    as_card(invoice, card_account_number="")
    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, lines_of(invoice))
    assert "card_account_number" in exc.value.message_dict


# --- credit transfer is unchanged ------------------------------------------


def test_credit_transfer_still_writes_the_payee_account(invoice):
    means = ubl_of(invoice).find("cac:PaymentMeans", NS)
    assert means.find("cbc:PaymentMeansCode", NS).text == "58"
    assert means.find("cac:PayeeFinancialAccount/cbc:ID", NS).text is not None
    assert means.find("cac:PaymentMandate", NS) is None
    assert means.find("cac:CardAccount", NS) is None


# --- CII and the official validator -----------------------------------------


@pytest.mark.parametrize("kind", ["debit", "card"])
def test_cii_writes_the_same_payment_details(invoice, kind):
    pytest.importorskip("drafthorse")
    from django_xrechnung.cii import render_cii

    invoice.xml_syntax = "cii"
    (as_direct_debit if kind == "debit" else as_card)(invoice)
    lines = lines_of(invoice)
    # Parsed, not string-matched: lxml serializes to ASCII by default, which turns
    # the umlaut in the cardholder's name into a numeric entity.
    root = etree.fromstring(render_cii(invoice, lines, validate_invoice(invoice, lines)))
    if kind == "debit":
        terms = root.find(f".//{{{RAM}}}SpecifiedTradePaymentTerms")
        assert terms.find(f"{{{RAM}}}DirectDebitMandateID").text == "MANDAT-2026-1"
        payer = root.find(f".//{{{RAM}}}PayerPartyDebtorFinancialAccount")
        assert payer.find(f"{{{RAM}}}IBANID").text == DEBITED
    else:
        card = root.find(f".//{{{RAM}}}ApplicableTradeSettlementFinancialCard")
        assert card.find(f"{{{RAM}}}ID").text == "1234"
        assert card.find(f"{{{RAM}}}CardholderName").text == "E. Müller"


@pytest.mark.kosit
@pytest.mark.parametrize("syntax", ["ubl", "cii"])
@pytest.mark.parametrize("kind", ["debit", "card"])
def test_kosit_accepts_the_payment_means(invoice, syntax, kind):
    if syntax == "cii":
        pytest.importorskip("drafthorse")
    invoice.xml_syntax = syntax
    (as_direct_debit if kind == "debit" else as_card)(invoice)
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
