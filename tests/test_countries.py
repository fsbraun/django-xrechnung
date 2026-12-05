"""Countries beyond Germany: formats, currencies, profiles and cross-border invoices.

The unit tests pin the national formats. The ``kosit`` tests are the ones that
matter most: an invoice between two countries is only supported if the official
validator accepts what the app produces for it.
"""

import os
import re
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.utils import translation
from lxml import etree
from pypdf import PdfReader

from django_xrechnung.codelists import EAS_CODES, ENDPOINT_SCHEMES, endpoint_error
from django_xrechnung.countries import (
    COUNTRY_NAMES,
    CURRENCY_CHOICES,
    accounting_currency,
    iban_valid,
    postcode_error,
    vat_id_error,
)
from django_xrechnung.inbound_profiles import route
from django_xrechnung.models import XRechnungLineItem
from django_xrechnung.pdf import render_pdf
from django_xrechnung.profiles import PROFILES
from django_xrechnung.services import finalize_invoice, validate_invoice
from django_xrechnung.vat import REVERSE_CHARGE_REASON


def lines_of(invoice):
    return list(invoice.line_items.all())


def messages(invoice):
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, lines_of(invoice))
    return error.value.message_dict


# --- formats -------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "DE123456789",
        "ATU12345678",
        "BE0123456749",
        "FR00123456789",
        "NL123456789B01",
        "EL123456789",
        "SE123456789001",
        "IE1234567T",
        "IE1234567TW",
        "CHE123456789MWST",
        "NO123456789MVA",
        "GB123456789",
        "PL1234567890",
        # A country without a national format: prefix plus letters and digits.
        "US123456789",
    ],
)
def test_vat_ids_of_many_countries_are_accepted(value):
    assert vat_id_error(value) is None


@pytest.mark.parametrize(
    "value",
    [
        "DE123",  # too short
        "de123456789",  # lowercase prefix
        "DE 123456789",  # space
        "GR123456789",  # Greece uses EL
        "ZZ123456789",  # no such country
        "ATU1234567",  # one digit short
        "NL123456789",  # missing B01
        "FR123456789",  # missing the two-character key
        "INVALID",  # letters only
    ],
)
def test_malformed_vat_ids_are_refused(value):
    assert vat_id_error(value) is not None


@pytest.mark.parametrize(
    "country,value",
    [("DE", "28195"), ("NL", "1012 AB"), ("PL", "00-950"), ("PT", "1100-148"),
     ("AT", "1010"), ("LU", "L-1111"), ("IE", ""), ("IE", "D02 X285"), ("US", "")],
)
def test_postcodes_follow_their_country(country, value):
    assert postcode_error(country, value) is None


@pytest.mark.parametrize(
    "country,value",
    [("DE", "2819"), ("NL", "1012"), ("PL", "00950"), ("AT", "")],
)
def test_postcodes_in_the_wrong_format_are_refused(country, value):
    with translation.override("en"):
        message = str(postcode_error(country, value))
    assert str(COUNTRY_NAMES[country]) in message


@pytest.mark.parametrize(
    "value",
    [
        "DE89370400440532013000",
        "AT611904300234573201",
        "FR1420041010050500013M02606",
        "NL91ABNA0417164300",
        "PL61109010140000071219812874",
        "CH9300762011623852957",
    ],
)
def test_ibans_of_the_sepa_area_are_accepted(value):
    assert iban_valid(value)


@pytest.mark.parametrize(
    "value",
    [
        "DE89370400440532013001",  # check digits
        "DE8937040044053201300",  # length for DE
        "DE89 3704 0044 0532 0130 00",  # spaces
        "",
    ],
)
def test_invalid_ibans_are_refused(value):
    assert not iban_valid(value)


def test_the_accounting_currency_follows_the_seller_country():
    assert accounting_currency("DE") == "EUR"
    assert accounting_currency("BG") == "EUR"
    assert accounting_currency("PL") == "PLN"
    assert accounting_currency("CH") == "CHF"
    assert accounting_currency("US") is None


def test_endpoint_schemes_cover_the_whole_code_list():
    codes = [code for code, _label in ENDPOINT_SCHEMES]
    assert set(codes) == EAS_CODES
    assert codes[:4] == ["EM", "0204", "9930", "0088"]
    assert len(codes) == len(set(codes))


@pytest.mark.parametrize(
    "scheme,value,valid",
    [
        ("0208", "0123456749", True),
        ("0208", "0123456748", False),
        ("9925", "BE0123456749", True),
        ("9930", "FR00123456789", False),  # a French VAT ID under the German scheme
        ("9957", "FR00123456789", True),
        ("9957", "00123456789", True),  # some registers leave the prefix out
        ("9933", "EL123456789", True),
        ("9930", "12345", False),
        ("0192", "123456785", True),
        ("0192", "12345678", False),
        ("0009", "73282932000074", True),
        ("0037", "003712345678", True),  # no format check, but no spaces
        ("0037", "0037 12345678", False),
        ("XX", "anything", False),
    ],
)
def test_endpoint_formats(scheme, value, valid):
    assert (endpoint_error(scheme, value) is None) is valid


# --- the invoice ---------------------------------------------------------------


def test_a_foreign_buyer_is_accepted(invoice):
    invoice.buyer_country = "FR"
    invoice.buyer_postcode = "75001"
    invoice.buyer_city = "Paris"
    invoice.buyer_vat_id = "FR00123456789"
    invoice.save()
    validate_invoice(invoice, lines_of(invoice))


def test_the_postcode_is_checked_against_its_own_country(invoice):
    invoice.buyer_country = "NL"
    invoice.buyer_postcode = "28195"
    invoice.save()
    assert "buyer_postcode" in messages(invoice)


def test_a_country_without_postcodes_needs_none_outside_xrechnung(invoice):
    invoice.output_format = "facturx_cii"
    invoice.buyer_country = "IE"
    invoice.buyer_postcode = ""
    invoice.save()
    validate_invoice(invoice, lines_of(invoice))


def test_xrechnung_still_requires_every_postcode(invoice):
    invoice.buyer_country = "IE"
    invoice.buyer_postcode = ""
    invoice.save()
    assert "buyer_postcode" in messages(invoice)


def test_an_invoice_is_in_its_sellers_accounting_currency(invoice):
    invoice.currency = "CHF"
    invoice.save()
    assert "currency" in messages(invoice)


def test_a_polish_seller_invoices_in_zloty(invoice):
    invoice.output_format = "facturx_cii"
    invoice.supplier_country = "PL"
    invoice.supplier_vat_id = "PL1234567890"
    invoice.supplier_postcode = "00-950"
    invoice.supplier_city = "Warszawa"
    invoice.payment_account = "PL61109010140000071219812874"
    invoice.currency = "PLN"
    invoice.save()
    line = invoice.line_items.get()
    line.tax_rate = Decimal("23")
    line.save()
    invoice.refresh_from_db()
    validate_invoice(invoice, lines_of(invoice))


def test_a_rate_unknown_for_the_seller_country_is_a_warning(invoice):
    """Rates change; a table that lags behind must not stop anyone invoicing."""
    from django_xrechnung.rules import invoice_warnings

    line = invoice.line_items.get()
    line.tax_rate = Decimal("20")
    line.save()
    invoice.refresh_from_db()
    validate_invoice(invoice, list(invoice.line_items.all()))
    (warning,) = invoice_warnings(invoice, list(invoice.line_items.all()))
    assert "20 percent is not a VAT rate of Germany" in str(warning)


# --- profiles ------------------------------------------------------------------


XRECHNUNG_ONLY = [
    "buyer_reference",
    "supplier_contact_name",
    "supplier_contact_phone",
    "supplier_contact_email",
    "supplier_endpoint",
    "buyer_endpoint",
]


def test_xrechnung_requirements_stay_with_xrechnung(invoice_factory, db):
    draft = invoice_factory(**dict.fromkeys(XRECHNUNG_ONLY, ""))
    found = messages(draft)
    assert set(XRECHNUNG_ONLY) <= set(found)


def test_facturx_needs_only_what_en16931_and_the_vat_directive_need(invoice_factory, db):
    draft = invoice_factory(**dict.fromkeys(XRECHNUNG_ONLY, ""))
    draft.output_format = "facturx_cii"
    draft.save()
    validate_invoice(draft, lines_of(draft))


def test_the_vat_directive_address_is_required_in_every_profile(invoice_factory, db):
    draft = invoice_factory(buyer_street="")
    draft.output_format = "facturx_cii"
    draft.save()
    assert "buyer_street" in messages(draft)


def test_xrechnung_requires_a_complete_delivery_address(invoice):
    invoice.delivery_street = "Lagerweg 1"
    invoice.delivery_city = "Bremen"
    invoice.save()
    assert "delivery_postcode" in messages(invoice)  # BR-DE-11


@pytest.mark.parametrize("key", sorted(PROFILES))
def test_every_profile_has_a_validation_route(key):
    profile = PROFILES[key]
    for syntax in profile.syntaxes:
        declared = {"ubl": "ubl_invoice", "cii": "cii"}[syntax]
        assert route(declared, profile.identifier) is not None


# --- the PDF -------------------------------------------------------------------


def pdf_text(data):
    reader = PdfReader(BytesIO(bytes(data)))
    return " ".join(" ".join(p.extract_text() for p in reader.pages).split())


def test_the_pdf_names_countries_and_currency_in_the_documents_language(invoice):
    invoice.buyer_country = "FR"
    invoice.buyer_postcode = "75001"
    invoice.buyer_city = "Paris"
    invoice.document_locale = "en"
    invoice.save()
    lines = lines_of(invoice)
    totals = validate_invoice(invoice, lines)
    with translation.override("de"):
        text = pdf_text(render_pdf(invoice, lines, totals))
    assert "France" in text and "Germany" in text
    assert "Frankreich" not in text
    assert "EUR" in text


# --- code lists against the pinned rules ---------------------------------------


def codes_in_rules(rule):
    home = Path(os.environ["KOSIT_HOME"])
    found = []
    for stylesheet in sorted(home.glob("resources/*/*/xsl/EN16931-*-validation.xsl")):
        text = stylesheet.read_text(encoding="utf-8")
        end = text.index(f"[{rule}]")
        test = text[text.rindex('test="', 0, end) : end]
        found.append(frozenset(re.search(r"contains\('\s([^']*)\s'", test)[1].split()))
    assert len(found) == 2, "expected the UBL and the CII rules"
    return found


@pytest.mark.kosit
def test_country_codes_match_the_pinned_rules():
    """Exactly the codes both syntaxes accept: the UBL rules already know South
    Sudan, the CII rules still know the Netherlands Antilles instead."""
    ubl, cii = codes_in_rules("BR-CL-14")
    assert set(COUNTRY_NAMES) == ubl & cii


@pytest.mark.kosit
def test_offered_currencies_are_accepted_by_the_pinned_rules():
    offered = {code for code, _label in CURRENCY_CHOICES}
    for codes in codes_in_rules("BR-CL-04"):
        assert offered <= codes


# --- cross-border invoices through the official validator ------------------------


def reverse_charge(invoice):
    line = invoice.line_items.get()
    line.tax_category = "AE"
    line.tax_rate = Decimal("0")
    line.save()
    invoice.refresh_from_db()


def xml_of(invoice):
    return etree.fromstring(invoice.xml_content.encode())


@pytest.mark.kosit
@pytest.mark.parametrize("output_format", ["xrechnung_ubl", "facturx_cii"])
def test_german_seller_to_a_french_company_under_reverse_charge(
    invoice, output_format
):
    invoice.output_format = output_format
    invoice.buyer_name = "Exemple SARL"
    invoice.buyer_street = "1 rue de Rivoli"
    invoice.buyer_postcode = "75001"
    invoice.buyer_city = "Paris"
    invoice.buyer_country = "FR"
    invoice.buyer_vat_id = "FR00123456789"
    invoice.save()
    reverse_charge(invoice)
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert b"FR00123456789" in finished.xml_content.encode()
    assert REVERSE_CHARGE_REASON.encode() in finished.xml_content.encode()


@pytest.mark.kosit
def test_austrian_seller_to_a_german_authority_as_xrechnung(invoice):
    invoice.supplier_name = "Beispiel GmbH"
    invoice.supplier_street = "Ringstraße 1"
    invoice.supplier_postcode = "1010"
    invoice.supplier_city = "Wien"
    invoice.supplier_country = "AT"
    invoice.supplier_vat_id = "ATU12345678"
    invoice.payment_account = "AT611904300234573201"
    invoice.save()
    line = invoice.line_items.get()
    line.tax_rate = Decimal("20")
    line.save()
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"


@pytest.mark.kosit
def test_french_seller_to_a_belgian_company_as_minimal_facturx(invoice_factory, db):
    invoice = invoice_factory(
        **dict.fromkeys(XRECHNUNG_ONLY, ""),
        supplier_name="Exemple SAS",
        supplier_street="10 avenue des Champs-Élysées",
        supplier_postcode="75008",
        supplier_city="Paris",
        supplier_country="FR",
        supplier_vat_id="FR00123456789",
        buyer_name="Voorbeeld BV",
        buyer_street="Wetstraat 16",
        buyer_postcode="1000",
        buyer_city="Brussel",
        buyer_country="BE",
        buyer_vat_id="BE0123456749",
        payment_account="FR1420041010050500013M02606",
    )
    invoice.output_format = "facturx_cii"
    invoice.save()
    reverse_charge(invoice)
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    root = xml_of(finished)
    assert not root.xpath("//*[local-name()='BuyerReference']")


@pytest.mark.kosit
def test_polish_seller_in_zloty_as_facturx(invoice):
    invoice.output_format = "facturx_cii"
    invoice.supplier_country = "PL"
    invoice.supplier_vat_id = "PL1234567890"
    invoice.supplier_postcode = "00-950"
    invoice.supplier_city = "Warszawa"
    invoice.payment_account = "PL61109010140000071219812874"
    invoice.buyer_country = "PL"
    invoice.buyer_postcode = "30-001"
    invoice.buyer_city = "Kraków"
    invoice.currency = "PLN"
    invoice.save()
    line = invoice.line_items.get()
    line.tax_rate = Decimal("23")
    line.save()
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    root = xml_of(finished)
    assert root.xpath("//*[local-name()='InvoiceCurrencyCode']/text()") == ["PLN"]


@pytest.mark.kosit
def test_a_second_line_keeps_mixed_foreign_rates_valid(invoice):
    """An Austrian seller with a reduced rate beside the standard one."""
    invoice.supplier_country = "AT"
    invoice.supplier_vat_id = "ATU12345678"
    invoice.supplier_postcode = "1010"
    invoice.supplier_city = "Wien"
    invoice.save()
    first = invoice.line_items.get()
    first.tax_rate = Decimal("20")
    first.save()
    XRechnungLineItem.objects.create(
        invoice=invoice, position=2, description="Buch", unit_price=10, tax_rate=10
    )
    invoice.refresh_from_db()
    assert finalize_invoice(invoice).status == "finalized"
