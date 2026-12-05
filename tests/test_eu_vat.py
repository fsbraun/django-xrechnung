"""EU VAT rules: notices, exemption codes, O, a VAT accounting currency, rates,
category suggestions and the opt-in VAT ID check."""

import json
from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.urls import reverse
from lxml import etree
from pypdf import PdfReader

from django_xrechnung.countries import standard_rate, vat_rates
from django_xrechnung.line_sources import SourceLine, materialize_lines
from django_xrechnung.models import XRechnungLineItem
from django_xrechnung.pdf import render_pdf
from django_xrechnung.rules import invoice_warnings
from django_xrechnung.services import (
    check_buyer_vat_id,
    finalize_invoice,
    validate_invoice,
)
from django_xrechnung.ubl import NS, render_ubl
from django_xrechnung.vat import (
    EXEMPTION_CODE_CHOICES,
    REVERSE_CHARGE_REASON,
    article,
    exemption_details,
    suggest_category,
)

UBL = {key: value for key, value in NS.items() if key}


def lines_of(invoice):
    return list(invoice.line_items.all())


def messages(invoice):
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, lines_of(invoice))
    return error.value.message_dict


def categorize(invoice, category, rate="0"):
    line = invoice.line_items.get()
    line.tax_category = category
    line.tax_rate = Decimal(rate)
    line.save()
    invoice.refresh_from_db()
    return invoice


def ubl_of(invoice):
    lines = lines_of(invoice)
    return etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))


def french_company(invoice):
    invoice.buyer_name = "Exemple SARL"
    invoice.buyer_street = "1 rue de Rivoli"
    invoice.buyer_postcode = "75001"
    invoice.buyer_city = "Paris"
    invoice.buyer_country = "FR"
    invoice.buyer_vat_id = "FR00123456789"
    invoice.save()
    return invoice


def american_company(invoice):
    invoice.buyer_name = "Example Inc."
    invoice.buyer_street = "1 Main Street"
    invoice.buyer_postcode = "10001"
    invoice.buyer_city = "New York"
    invoice.buyer_country = "US"
    invoice.buyer_vat_id = ""
    invoice.save()
    return invoice


def pdf_text(data):
    reader = PdfReader(BytesIO(bytes(data)))
    return " ".join(" ".join(p.extract_text() for p in reader.pages).split())


# --- notices in the document language -------------------------------------------


@pytest.mark.parametrize(
    "language, expected",
    [("de", REVERSE_CHARGE_REASON), ("en", "Reverse charge")],
)
def test_the_reverse_charge_notice_follows_the_document_language(
    invoice, language, expected
):
    invoice.document_locale = language
    assert exemption_details(invoice, "AE") == {
        "exemption_reason_code": "VATEX-EU-AE",
        "exemption_reason": expected,
    }


def test_an_intra_community_supply_states_its_article(invoice):
    invoice.document_locale = "en"
    assert exemption_details(invoice, "K")["exemption_reason"] == (
        "Exempt intra-Community supply (Article 138 of Directive 2006/112/EC)"
    )
    invoice.document_locale = "de"
    assert exemption_details(invoice, "K")["exemption_reason"] == (
        "Steuerfreie innergemeinschaftliche Lieferung (Art. 138 MwStSystRL)"
    )


def test_a_reason_of_the_sellers_own_still_wins_for_k_and_g(invoice):
    invoice.tax_exemption_reason = "Eigener Wortlaut"
    assert exemption_details(invoice, "G")["exemption_reason"] == "Eigener Wortlaut"


# --- exemption codes ----------------------------------------------------------


@pytest.mark.parametrize(
    "code, expected",
    [
        ("VATEX-EU-132-1I", "132(1)(i)"),
        ("VATEX-EU-79-C", "79(c)"),
        ("VATEX-EU-151-1AA", "151(1)(aa)"),
        ("VATEX-EU-143-1FA", "143(1)(fa)"),
        ("VATEX-EU-135-1", "135(1)"),
        ("VATEX-EU-309", "309"),
        ("VATEX-FR-FRANCHISE", None),
    ],
)
def test_codes_name_their_article(code, expected):
    assert article(code) == expected


def test_an_exempt_line_may_give_a_code_instead_of_a_reason(invoice):
    categorize(invoice, "E")
    assert "tax_exemption_reason" in messages(invoice)
    invoice.tax_exemption_code = "VATEX-EU-132-1I"
    invoice.save()
    category = ubl_of(invoice).find("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory", UBL)
    assert category.find("cbc:TaxExemptionReasonCode", UBL).text == "VATEX-EU-132-1I"
    assert category.find("cbc:TaxExemptionReason", UBL).text == (
        "Steuerfrei nach Art. 132(1)(i) MwStSystRL"
    )


def test_a_reason_and_a_code_are_both_written(invoice):
    categorize(invoice, "E")
    invoice.tax_exemption_code = "VATEX-EU-132-1I"
    invoice.tax_exemption_reason = "Steuerfrei nach § 4 Nr. 21 UStG"
    invoice.save()
    category = ubl_of(invoice).find("cac:TaxTotal/cac:TaxSubtotal/cac:TaxCategory", UBL)
    assert category.find("cbc:TaxExemptionReason", UBL).text == (
        "Steuerfrei nach § 4 Nr. 21 UStG"
    )


def test_a_code_without_exempt_lines_is_refused(invoice):
    invoice.tax_exemption_code = "VATEX-EU-132-1I"
    invoice.save()
    assert "tax_exemption_code" in messages(invoice)


@pytest.mark.kosit
def test_offered_exemption_codes_are_in_the_pinned_code_list():
    from tests.test_countries import codes_in_rules

    offered = {code for code, _label in EXEMPTION_CODE_CHOICES}
    for codes in codes_in_rules("BR-CL-22"):
        assert offered <= codes


@pytest.mark.kosit
@pytest.mark.parametrize("output_format", ["xrechnung_ubl", "facturx_cii"])
def test_an_exemption_code_passes_the_official_rules(invoice, output_format):
    invoice.output_format = output_format
    invoice.tax_exemption_code = "VATEX-EU-132-1I"
    invoice.save()
    categorize(invoice, "E")
    finished = finalize_invoice(invoice)
    assert b"VATEX-EU-132-1I" in finished.xml_content.encode()


# --- not subject to VAT (O) ---------------------------------------------------------


def outside_scope(invoice):
    """A German consultant's service to a US company: not taxable in the EU."""
    american_company(invoice)
    invoice.output_format = "facturx_cii"
    invoice.supplier_identifier = "HRB 12345"
    invoice.save()
    return categorize(invoice, "O")


def test_outside_scope_needs_a_seller_identifier(invoice):
    outside_scope(invoice)
    invoice.supplier_identifier = ""
    invoice.save()
    assert "BR-O-02" in str(messages(invoice)["supplier_identifier"])


def test_outside_scope_cannot_be_mixed(invoice):
    outside_scope(invoice)
    XRechnungLineItem.objects.create(
        invoice=invoice, position=2, description="Taxed", unit_price=Decimal("10")
    )
    invoice.refresh_from_db()
    assert "BR-O-11" in str(messages(invoice)["line_items"])


def test_outside_scope_leaves_out_rates_and_vat_ids(invoice):
    from django_xrechnung.cii import render_cii

    outside_scope(invoice)
    invoice.buyer_vat_id = "GB123456789"
    invoice.save()
    lines = lines_of(invoice)
    totals = validate_invoice(invoice, lines)
    root = etree.fromstring(render_cii(invoice, lines, totals))
    assert not root.xpath("//*[local-name()='RateApplicablePercent']")
    assert not root.xpath("//*[local-name()='SpecifiedTaxRegistration']/*[@schemeID='VA']")
    assert root.xpath("//*[local-name()='ExemptionReasonCode']/text()") == ["VATEX-EU-O"]
    invoice.output_format = "xrechnung_ubl"
    invoice.save()
    lines = lines_of(invoice)
    ubl = etree.fromstring(render_ubl(invoice, lines, totals))
    assert not ubl.xpath("//cbc:Percent", namespaces=UBL)
    assert not ubl.xpath("//cac:PartyTaxScheme[cac:TaxScheme/cbc:ID='VAT']", namespaces=UBL)


@pytest.mark.kosit
def test_outside_scope_passes_the_official_rules_as_facturx(invoice):
    outside_scope(invoice)
    invoice.document_locale = "en"
    invoice.save()
    finished = finalize_invoice(invoice)
    assert b"Not subject to VAT" in finished.xml_content.encode()
    assert b"DE123456789" not in finished.xml_content.encode()


# --- a VAT accounting currency (BT-6, BT-111) -------------------------------------


def in_dollars(invoice):
    american_company(invoice)
    invoice.currency = "USD"
    invoice.tax_currency = "EUR"
    invoice.tax_exchange_rate = Decimal("0.9123")
    invoice.save()
    return invoice


def test_a_foreign_currency_needs_the_accounting_currency(invoice):
    american_company(invoice)
    invoice.currency = "USD"
    invoice.save()
    assert "EUR" in str(messages(invoice)["currency"])


@pytest.mark.parametrize(
    "tax_currency, rate, field",
    [
        ("EUR", None, "tax_exchange_rate"),
        ("", Decimal("1.1"), "tax_exchange_rate"),
        ("CHF", Decimal("1.1"), "tax_currency"),
    ],
)
def test_the_accounting_currency_and_rate_go_together(invoice, tax_currency, rate, field):
    in_dollars(invoice)
    invoice.tax_currency = tax_currency
    invoice.tax_exchange_rate = rate
    invoice.save()
    assert field in messages(invoice)


def test_the_accounting_currency_must_differ_from_the_invoice_currency(invoice):
    invoice.tax_currency = "EUR"
    invoice.tax_exchange_rate = Decimal("1")
    invoice.save()
    assert "tax_currency" in messages(invoice)


def test_the_vat_total_is_converted_once_and_written_twice(invoice):
    in_dollars(invoice)
    root = ubl_of(invoice)
    assert root.find("cbc:TaxCurrencyCode", UBL).text == "EUR"
    totals = root.findall("cac:TaxTotal", UBL)
    assert len(totals) == 2
    assert totals[0].find("cbc:TaxAmount", UBL).text == "19.00"
    second = totals[1].find("cbc:TaxAmount", UBL)
    # 19.00 USD x 0.9123 = 17.3337, rounded half up to cents.
    assert (second.text, second.get("currencyID")) == ("17.33", "EUR")
    assert totals[1].find("cac:TaxSubtotal", UBL) is None


def test_the_pdf_shows_the_vat_in_the_accounting_currency(invoice):
    in_dollars(invoice)
    lines = lines_of(invoice)
    text = pdf_text(render_pdf(invoice, lines, validate_invoice(invoice, lines)))
    assert "17,33 EUR" in text and "1 USD = 0,9123 EUR" in text


@pytest.mark.kosit
@pytest.mark.parametrize("output_format", ["xrechnung_ubl", "xrechnung_cii", "facturx_cii"])
def test_a_dollar_invoice_passes_the_official_rules(invoice, output_format):
    in_dollars(invoice)
    invoice.output_format = output_format
    invoice.save()
    categorize(invoice, "S", "19")
    finished = finalize_invoice(invoice)
    root = etree.fromstring(finished.xml_content.encode())
    assert "17.33" in root.xpath("//*[local-name()='TaxAmount' or local-name()='TaxTotalAmount'][@currencyID='EUR']/text()")


# --- rates by country and date ---------------------------------------------------


def test_rates_follow_the_date():
    assert vat_rates("EE", date(2025, 6, 30))[0] == Decimal("22")
    assert vat_rates("EE", date(2025, 7, 1))[0] == Decimal("24")
    assert standard_rate("DE", date(2020, 8, 1)) == Decimal("16")
    assert standard_rate("DE", date(2026, 1, 1)) == Decimal("19")
    assert vat_rates("US") is None


def test_a_rate_of_the_service_date_raises_no_warning(invoice):
    invoice.service_date = date(2020, 8, 1)
    invoice.save()
    categorize(invoice, "S", "16")
    assert invoice_warnings(invoice, lines_of(invoice)) == []
    invoice.service_date = date(2026, 9, 9)
    invoice.save()
    assert len(invoice_warnings(invoice, lines_of(invoice))) == 1


def test_a_consumer_elsewhere_in_the_eu_may_pay_their_own_rate(invoice):
    """The One-Stop Shop: a German seller charging French VAT to a consumer."""
    french_company(invoice)
    invoice.buyer_vat_id = ""
    invoice.save()
    categorize(invoice, "S", "20")
    assert invoice_warnings(invoice, lines_of(invoice)) == []
    invoice.buyer_vat_id = "FR00123456789"
    invoice.save()
    assert len(invoice_warnings(invoice, lines_of(invoice))) == 1


def test_warnings_reach_the_review_page_and_the_api(client, accountant, invoice):
    categorize(invoice, "S", "20")
    client.force_login(accountant)
    page = client.get(reverse("django_xrechnung:invoice_detail", args=[invoice.pk]))
    assert "20 percent is not a VAT rate of Germany" in page.content.decode()
    data = client.get(
        reverse("django_xrechnung:api_invoice_detail", args=[invoice.pk])
    ).json()
    assert len(data["warnings"]) == 1
    assert data["suggested_tax_category"] == {"goods": "S", "services": "S"}


def test_the_admin_line_help_names_the_sellers_rates(client, accountant, invoice):
    client.force_login(accountant)
    invoice.supplier_country = "AT"
    invoice.save()
    response = client.get(
        reverse("admin:django_xrechnung_xrechnunginvoice_change", args=[invoice.pk])
    )
    assert "Standard-rated lines in Austria use 4.9, 10, 13, 20" in response.content.decode()


# --- category suggestions ----------------------------------------------------------


@pytest.mark.parametrize(
    "seller, buyer, vat_id, business, supply, expected",
    [
        ("DE", "DE", "", None, "goods", "S"),
        ("DE", "FR", "FR00123456789", None, "goods", "K"),
        ("DE", "FR", "FR00123456789", None, "services", "AE"),
        ("DE", "FR", "", None, "services", "S"),
        ("DE", "US", "", True, "services", "O"),
        ("DE", "US", "", None, "services", "S"),
        ("DE", "CH", "", None, "goods", "G"),
        ("DE", "XI", "XI123456789", None, "goods", "K"),
        ("DE", "XI", "XI123456789", None, "services", "O"),
        ("CH", "DE", "DE123456789", None, "services", None),
    ],
)
def test_suggestions_follow_the_general_eu_rules(
    seller, buyer, vat_id, business, supply, expected
):
    suggestion = suggest_category(
        seller, buyer, supply=supply, buyer_vat_id=vat_id, business=business
    )
    assert getattr(suggestion, "category", None) == expected


def test_a_line_source_may_leave_category_and_rate_open(invoice):
    french_company(invoice)
    materialize_lines(
        invoice,
        [
            SourceLine("Maschine", Decimal("100"), tax_category="", supply="goods"),
            SourceLine("Wartung", Decimal("50"), tax_category="", supply="services"),
            SourceLine("Versand", Decimal("10")),
        ],
        replace=True,
    )
    assert [
        (line.tax_category, line.tax_rate) for line in invoice.line_items.all()
    ] == [("K", Decimal("0")), ("AE", Decimal("0")), ("S", Decimal("19"))]


def test_a_suggestion_needs_to_know_goods_from_services(invoice):
    with pytest.raises(ValidationError, match="goods or services"):
        materialize_lines(
            invoice, [SourceLine("?", Decimal("1"), tax_category="")], replace=True
        )


def test_the_standard_rate_follows_the_seller_country(invoice):
    invoice.supplier_country = "AT"
    invoice.save()
    materialize_lines(invoice, [SourceLine("Beratung", Decimal("1"))], replace=True)
    assert invoice.line_items.get().tax_rate == Decimal("20")


# --- the opt-in VAT ID check ---------------------------------------------------


CHECKS = []


def fake_check(vat_id, *, requester_vat_id):
    CHECKS.append((vat_id, requester_vat_id))
    return {
        "valid": not vat_id.endswith("0"),
        "name": "Exemple SARL",
        "address": "Paris",
        "request_identifier": "WAPIAAAAX",
    }


@pytest.fixture
def vat_check(settings):
    CHECKS.clear()
    settings.DJANGO_XRECHNUNG = {
        **getattr(settings, "DJANGO_XRECHNUNG", {}),
        "VAT_ID_CHECK": "tests.test_eu_vat.fake_check",
    }
    return settings


def test_no_check_without_the_setting(invoice):
    french_company(invoice)
    with pytest.raises(ImproperlyConfigured):
        check_buyer_vat_id(invoice)


def test_a_check_is_stored_with_the_id_it_checked(vat_check, invoice):
    french_company(invoice)
    result = check_buyer_vat_id(invoice)
    assert CHECKS == [("FR00123456789", "DE123456789")]
    invoice.refresh_from_db()
    assert invoice.buyer_vat_check == result
    assert result["valid"] and result["request_identifier"] == "WAPIAAAAX"


def test_an_invalid_result_blocks_reverse_charge(vat_check, invoice):
    french_company(invoice)
    invoice.buyer_vat_id = "FR12345678900"
    invoice.save()
    categorize(invoice, "AE")
    assert not check_buyer_vat_id(invoice)["valid"]
    invoice.refresh_from_db()
    assert "invalid" in str(messages(invoice)["buyer_vat_id"])
    # A different ID makes the old result irrelevant.
    invoice.buyer_vat_id = "FR00123456789"
    invoice.save()
    validate_invoice(invoice, lines_of(invoice))


def test_a_check_can_be_required(vat_check, invoice):
    vat_check.DJANGO_XRECHNUNG = {
        **vat_check.DJANGO_XRECHNUNG,
        "REQUIRE_VAT_ID_CHECK": True,
    }
    french_company(invoice)
    categorize(invoice, "AE")
    assert "Check the buyer VAT ID" in str(messages(invoice)["buyer_vat_id"])
    check_buyer_vat_id(invoice)
    invoice.refresh_from_db()
    validate_invoice(invoice, lines_of(invoice))


def test_the_check_endpoint(vat_check, client, accountant, invoice):
    french_company(invoice)
    client.force_login(accountant)
    url = reverse("django_xrechnung:api_invoice_check_vat_id", args=[invoice.pk])
    response = client.post(url)
    assert response.status_code == 200 and response.json()["valid"] is True
    vat_check.DJANGO_XRECHNUNG = {}
    assert client.post(url).status_code == 501


def test_the_admin_action_checks_drafts(vat_check, client, accountant, invoice):
    french_company(invoice)
    client.force_login(accountant)
    response = client.post(
        reverse("admin:django_xrechnung_xrechnunginvoice_changelist"),
        {"action": "check_vat_ids", "_selected_action": [invoice.pk]},
        follow=True,
    )
    assert "FR00123456789 is valid" in response.content.decode()
    invoice.refresh_from_db()
    assert invoice.buyer_vat_check["valid"]


@pytest.mark.kosit
def test_the_check_is_part_of_the_evidence(vat_check, invoice):
    french_company(invoice)
    categorize(invoice, "AE")
    check_buyer_vat_id(invoice)
    finished = finalize_invoice(invoice)
    assert finished.evidence["buyer_vat_check"]["request_identifier"] == "WAPIAAAAX"


def test_the_vies_client_reads_the_answer(monkeypatch):
    from django_xrechnung import vies

    sent = {}

    class Response(BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def urlopen(request, timeout):
        sent.update(json.loads(request.data), url=request.full_url)
        return Response(
            json.dumps(
                {"valid": True, "name": "EXEMPLE SARL", "address": "---",
                 "requestIdentifier": "WAPI123"}
            ).encode()
        )

    monkeypatch.setattr(vies.urllib.request, "urlopen", urlopen)
    result = vies.check_vat_id("FR00123456789", requester_vat_id="DE123456789")
    assert sent == {
        "countryCode": "FR",
        "vatNumber": "00123456789",
        "requesterMemberStateCode": "DE",
        "requesterNumber": "123456789",
        "url": vies.VIES_URL,
    }
    assert result == {
        "valid": True,
        "name": "EXEMPLE SARL",
        "address": "",
        "request_identifier": "WAPI123",
    }


def test_an_unreachable_vies_is_no_answer(monkeypatch):
    from django_xrechnung import vies

    def urlopen(request, timeout):
        raise OSError("timed out")

    monkeypatch.setattr(vies.urllib.request, "urlopen", urlopen)
    with pytest.raises(vies.VatCheckUnavailable):
        vies.check_vat_id("FR00123456789")
