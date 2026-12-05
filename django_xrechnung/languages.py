"""The languages a document is written in, and how it writes numbers, dates and
addresses.

A document's language is a property of the document (``document_locale``), not of
whoever looks at it: a PDF rendered again must be the document that was issued.
Everything here therefore works in the *active* language, and the renderer
activates the document's own with ``translation.override`` around it.

Only what the buyer reads is translated into every language here: the PDF, the
VAT notices and the unit abbreviations. The admin is German and English.
"""

from decimal import Decimal

from django.utils import formats, translation
from django.utils.translation import gettext_lazy as _

DOCUMENT_LANGUAGES = [
    ("de", _("German")),
    ("en", _("English")),
    ("fr", _("French")),
    ("nl", _("Dutch")),
    ("it", _("Italian")),
    ("es", _("Spanish")),
    ("pl", _("Polish")),
]
#: The message contexts of the strings a document shows. Every document language
#: translates all of them; tests/test_document_languages.py checks it.
DOCUMENT_CONTEXTS = ("invoice PDF", "VAT notice", "PDF tax label", "unit abbreviation")

# Django's short date format suits every document language but two:
# English gives the American m/d/Y, which a European reader takes for d/m/Y, and
# Polish invoices write the day with dots, not the dashes Django uses.
_DATE_FORMATS = {"en": "j F Y", "pl": "d.m.Y"}

# Countries whose post writes the postcode after the town: on a line of its own
# (as in the United Kingdom), or on the town's line (as in the United States).
_POSTCODE_LINE_AFTER_TOWN = {"GB", "IE", "MT"}
_POSTCODE_AFTER_TOWN = {"AU", "CA", "IN", "LV", "NZ", "SG", "US"}


def amount(value):
    """A money amount with two decimals, grouped as the language groups it."""
    return formats.number_format(
        Decimal(value), 2, use_l10n=True, force_grouping=True
    )


def figure(value, *, places=0, most=6):
    """A quantity, price or rate: at least ``places`` decimals, at most ``most``,
    and no trailing zeros beyond the minimum."""
    value = Decimal(value)
    exponent = value.normalize().as_tuple().exponent
    decimals = min(max(-exponent if exponent < 0 else 0, places), most)
    return formats.number_format(
        value, decimals, use_l10n=True, force_grouping=True
    )


def percent(value):
    """A VAT or discount rate: ``19 %`` in most languages, ``19%`` in English."""
    number = figure(value, most=2)
    return f"{number}%" if translation.get_language() == "en" else f"{number} %"


def day(value):
    """A date, in the language's short form, or ``""`` for none."""
    if not value:
        return ""
    language = (translation.get_language() or "").split("-")[0]
    return formats.date_format(
        value, _DATE_FORMATS.get(language, "SHORT_DATE_FORMAT"), use_l10n=True
    )


def address_lines(street, postcode, city, country=None, country_name=""):
    """The lines of a postal address, in the order its country writes them.

    Most of Europe puts the postcode before the town. ``country_name`` is printed
    last when given; leave it empty for an address in the reader's own country.
    """
    lines = [street] if street else []
    if country in _POSTCODE_LINE_AFTER_TOWN:
        lines += [part for part in (city, postcode) if part]
    elif country in _POSTCODE_AFTER_TOWN:
        lines.append(" ".join(part for part in (city, postcode) if part))
    else:
        lines.append(" ".join(part for part in (postcode, city) if part))
    if country_name:
        lines.append(str(country_name))
    return [line for line in lines if line]
