"""Document languages: complete catalogues, and numbers, dates and addresses that
follow the document's language and the address's country."""

import re
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from django.utils import translation
from pypdf import PdfReader

from django_xrechnung.languages import (
    DOCUMENT_CONTEXTS,
    DOCUMENT_LANGUAGES,
    address_lines,
    amount,
    day,
    figure,
    percent,
)
from django_xrechnung.pdf import render_pdf
from django_xrechnung.services import calculate_totals

LOCALE = Path(__file__).parent.parent / "django_xrechnung" / "locale"


def entries(language):
    """(context, msgid, msgstr) for every entry of a catalogue."""
    text = (LOCALE / language / "LC_MESSAGES" / "django.po").read_text("utf-8")

    def joined(field, block):
        match = re.search(rf'^{field} ((?:"(?:[^"\\]|\\.)*"\s*)+)', block, re.M)
        return "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', match[1])) if match else None

    for block in text.split("\n\n"):
        if "#, fuzzy" in block:
            yield joined("msgctxt", block), joined("msgid", block), ""
        elif joined("msgid", block):
            yield joined("msgctxt", block), joined("msgid", block), joined("msgstr", block)


def document_entries(language):
    return [
        (context, msgid, msgstr)
        for context, msgid, msgstr in entries(language)
        if context and context.startswith(DOCUMENT_CONTEXTS)
    ]


@pytest.mark.parametrize("language", [code for code, _name in DOCUMENT_LANGUAGES if code != "en"])
def test_every_document_string_is_translated(language):
    found = document_entries(language)
    # The German catalogue is the reference: the same strings, all translated.
    assert {(c, m) for c, m, _s in found} == {(c, m) for c, m, _s in document_entries("de")}
    assert len(found) > 70
    assert [(c, m) for c, m, s in found if not s] == []


@pytest.mark.parametrize("language", [code for code, _name in DOCUMENT_LANGUAGES if code != "en"])
def test_the_compiled_catalogue_has_every_document_string(language):
    """The .mo is what reaches the PDF; a stale one prints English."""
    import gettext

    with (LOCALE / language / "LC_MESSAGES" / "django.mo").open("rb") as handle:
        compiled = gettext.GNUTranslations(handle)
    stale = [
        msgid
        for context, msgid, msgstr in document_entries(language)
        if compiled.gettext(f"{context}\x04{msgid}") != msgstr
    ]
    assert stale == [], "run compilemessages and commit django.mo"


@pytest.mark.parametrize("language", [code for code, _name in DOCUMENT_LANGUAGES if code != "en"])
def test_translations_keep_their_placeholders(language):
    named = re.compile(r"%\(\w+\)s")
    for _context, msgid, msgstr in document_entries(language):
        assert set(named.findall(msgid)) == set(named.findall(msgstr)), msgid


@pytest.mark.parametrize(
    "language, money, rate, when",
    [
        ("de", "1.234,50", "19 %", "09.09.2026"),
        ("en", "1,234.50", "19%", "9 September 2026"),
        ("fr", "1\u00a0234,50", "19\u00a0%", "09/09/2026"),
        ("nl", "1.234,50", "19\u00a0%", "9-9-2026"),
        ("it", "1.234,50", "19 %", "09/09/2026"),
        ("es", "1\u00a0234,50", "19\u00a0%", "09/09/2026"),
        ("pl", "1 234,50", "19 %", "09.09.2026"),
    ],
)
def test_numbers_and_dates_follow_the_language(language, money, rate, when):
    """Django's own conventions for each language, except where languages.py
    overrides a date format."""
    with translation.override(language):
        assert amount(Decimal("1234.5")) == money
        assert percent(Decimal("19.00")) == rate
        assert day(date(2026, 9, 9)) == when


def test_figures_show_the_decimals_they_have():
    with translation.override("de"):
        assert figure(Decimal("2.000"), most=3) == "2"
        assert figure(Decimal("1.500"), most=3) == "1,5"
        assert figure(Decimal("50.000000"), places=2) == "50,00"
        assert figure(Decimal("1.234567"), places=2) == "1,234567"
        assert percent(Decimal("7.70")) == "7,7 %"
        assert day(None) == ""


@pytest.mark.parametrize(
    "country, expected",
    [
        ("DE", ["Musterstraße 1", "10115 Berlin", "Deutschland"]),
        ("GB", ["10 Downing Street", "London", "SW1A 2AA", "Deutschland"]),
        ("US", ["1 Main Street", "New York 10001", "Deutschland"]),
    ],
)
def test_the_postcode_goes_where_the_country_puts_it(country, expected):
    street, postcode, city = {
        "DE": ("Musterstraße 1", "10115", "Berlin"),
        "GB": ("10 Downing Street", "SW1A 2AA", "London"),
        "US": ("1 Main Street", "10001", "New York"),
    }[country]
    assert address_lines(street, postcode, city, country, "Deutschland") == expected


def test_an_address_leaves_out_what_is_empty():
    assert address_lines("", "", "Valletta", "MT") == ["Valletta"]


def pdf_text(invoice):
    lines = list(invoice.line_items.all())
    reader = PdfReader(BytesIO(render_pdf(invoice, lines, calculate_totals(lines))))
    return " ".join(" ".join(page.extract_text() for page in reader.pages).split())


@pytest.mark.parametrize(
    "language, words",
    [
        ("de", ["Rechnung INV-", "Zahlbetrag 119,00 EUR", "Seite 1 / 1", "Std."]),
        ("en", ["Invoice INV-", "Amount due 119.00 EUR", "Page 1 / 1", "9 September 2026"]),
        ("fr", ["Facture INV-", "Net à payer 119,00 EUR", "virement SEPA"]),
        ("nl", ["Factuur INV-", "Te betalen 119,00 EUR", "Pagina 1 / 1"]),
        ("it", ["Fattura INV-", "Importo da pagare 119,00 EUR", "Pagina 1 / 1"]),
        ("es", ["Factura INV-", "Importe a pagar 119,00 EUR", "Página 1 / 1"]),
        ("pl", ["Faktura INV-", "Do zapłaty 119,00 EUR", "Strona 1 / 1", "godz."]),
    ],
)
def test_the_pdf_is_written_in_its_language(invoice, language, words):
    invoice.document_locale = language
    invoice.save()
    text = pdf_text(invoice)
    for word in words:
        assert word in text


def test_the_reader_does_not_change_the_document(invoice):
    invoice.document_locale = "fr"
    invoice.save()
    with translation.override("de"):
        assert "Facture INV-" in pdf_text(invoice)


def test_a_direct_debit_shows_the_mandate_not_an_iban(invoice):
    invoice.payment_means_code = "59"
    invoice.mandate_reference = "MANDAT-1"
    invoice.creditor_identifier = "DE98ZZZ09999999999"
    invoice.debited_account = "DE02120300000000202051"
    invoice.save()
    text = pdf_text(invoice)
    assert "Zahlung per SEPA-Lastschrift" in text
    assert "Mandatsreferenz: MANDAT-1" in text
    assert "DE98ZZZ09999999999" in text
    assert "Belastetes Konto: DE02120300000000202051" in text
    assert "Überweisung" not in text


def test_a_card_payment_names_the_card(invoice):
    invoice.document_locale = "en"
    invoice.payment_means_code = "48"
    invoice.card_account_number = "1234"
    invoice.card_holder_name = "Erika Müller"
    invoice.save()
    text = pdf_text(invoice)
    assert "Payment by card" in text and "Card: 1234" in text
    assert "Cardholder: Erika Müller" in text
