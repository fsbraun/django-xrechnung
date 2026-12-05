"""Countries as data: names, VAT ID and postcode formats, IBAN lengths, currencies.

COUNTRY_NAMES holds exactly the codes the pinned EN 16931 rules accept as a country
(BR-CL-14) in both UBL and CII: ISO 3166-1 alpha-2, plus ``1A`` for Kosovo and
``XI`` for Northern Ireland. South Sudan is missing because the CII rules do not
know it yet. tests/test_countries.py compares it with an installed validator, like
the code lists in ``django_xrechnung.codelists``.

The format tables are deliberately incomplete. A country without an entry is
checked only as far as EN 16931 itself goes: a VAT ID still needs a valid country
prefix (BR-CO-09), and an IBAN still needs its check digits. A country with an
entry gets the stricter, national check. Adding an entry is the way to tighten a
country, never a reason to reject one that is missing.
"""

import re
from datetime import date
from decimal import Decimal

from django.utils.translation import gettext_lazy as _


def gettext_noop(message):
    """Mark a string for translation without touching Django at all.

    Django's own gettext_noop reads settings.USE_I18N, and the hybrid check's
    worker process imports this module without any settings. makemessages finds
    the strings by this function's name all the same.
    """
    return message


# English names, marked for translation but not translated here: this module is
# imported where Django is not set up (the hybrid check's worker process).
_ENGLISH_NAMES = {
    "1A": gettext_noop("Kosovo"),
    "AD": gettext_noop("Andorra"),
    "AE": gettext_noop("United Arab Emirates"),
    "AF": gettext_noop("Afghanistan"),
    "AG": gettext_noop("Antigua & Barbuda"),
    "AI": gettext_noop("Anguilla"),
    "AL": gettext_noop("Albania"),
    "AM": gettext_noop("Armenia"),
    "AO": gettext_noop("Angola"),
    "AQ": gettext_noop("Antarctica"),
    "AR": gettext_noop("Argentina"),
    "AS": gettext_noop("American Samoa"),
    "AT": gettext_noop("Austria"),
    "AU": gettext_noop("Australia"),
    "AW": gettext_noop("Aruba"),
    "AX": gettext_noop("Åland Islands"),
    "AZ": gettext_noop("Azerbaijan"),
    "BA": gettext_noop("Bosnia & Herzegovina"),
    "BB": gettext_noop("Barbados"),
    "BD": gettext_noop("Bangladesh"),
    "BE": gettext_noop("Belgium"),
    "BF": gettext_noop("Burkina Faso"),
    "BG": gettext_noop("Bulgaria"),
    "BH": gettext_noop("Bahrain"),
    "BI": gettext_noop("Burundi"),
    "BJ": gettext_noop("Benin"),
    "BL": gettext_noop("St. Barthélemy"),
    "BM": gettext_noop("Bermuda"),
    "BN": gettext_noop("Brunei"),
    "BO": gettext_noop("Bolivia"),
    "BQ": gettext_noop("Caribbean Netherlands"),
    "BR": gettext_noop("Brazil"),
    "BS": gettext_noop("Bahamas"),
    "BT": gettext_noop("Bhutan"),
    "BV": gettext_noop("Bouvet Island"),
    "BW": gettext_noop("Botswana"),
    "BY": gettext_noop("Belarus"),
    "BZ": gettext_noop("Belize"),
    "CA": gettext_noop("Canada"),
    "CC": gettext_noop("Cocos (Keeling) Islands"),
    "CD": gettext_noop("Congo - Kinshasa"),
    "CF": gettext_noop("Central African Republic"),
    "CG": gettext_noop("Congo - Brazzaville"),
    "CH": gettext_noop("Switzerland"),
    "CI": gettext_noop("Côte d’Ivoire"),
    "CK": gettext_noop("Cook Islands"),
    "CL": gettext_noop("Chile"),
    "CM": gettext_noop("Cameroon"),
    "CN": gettext_noop("China"),
    "CO": gettext_noop("Colombia"),
    "CR": gettext_noop("Costa Rica"),
    "CU": gettext_noop("Cuba"),
    "CV": gettext_noop("Cape Verde"),
    "CW": gettext_noop("Curaçao"),
    "CX": gettext_noop("Christmas Island"),
    "CY": gettext_noop("Cyprus"),
    "CZ": gettext_noop("Czechia"),
    "DE": gettext_noop("Germany"),
    "DJ": gettext_noop("Djibouti"),
    "DK": gettext_noop("Denmark"),
    "DM": gettext_noop("Dominica"),
    "DO": gettext_noop("Dominican Republic"),
    "DZ": gettext_noop("Algeria"),
    "EC": gettext_noop("Ecuador"),
    "EE": gettext_noop("Estonia"),
    "EG": gettext_noop("Egypt"),
    "EH": gettext_noop("Western Sahara"),
    "ER": gettext_noop("Eritrea"),
    "ES": gettext_noop("Spain"),
    "ET": gettext_noop("Ethiopia"),
    "FI": gettext_noop("Finland"),
    "FJ": gettext_noop("Fiji"),
    "FK": gettext_noop("Falkland Islands"),
    "FM": gettext_noop("Micronesia"),
    "FO": gettext_noop("Faroe Islands"),
    "FR": gettext_noop("France"),
    "GA": gettext_noop("Gabon"),
    "GB": gettext_noop("United Kingdom"),
    "GD": gettext_noop("Grenada"),
    "GE": gettext_noop("Georgia"),
    "GF": gettext_noop("French Guiana"),
    "GG": gettext_noop("Guernsey"),
    "GH": gettext_noop("Ghana"),
    "GI": gettext_noop("Gibraltar"),
    "GL": gettext_noop("Greenland"),
    "GM": gettext_noop("Gambia"),
    "GN": gettext_noop("Guinea"),
    "GP": gettext_noop("Guadeloupe"),
    "GQ": gettext_noop("Equatorial Guinea"),
    "GR": gettext_noop("Greece"),
    "GS": gettext_noop("South Georgia & South Sandwich Islands"),
    "GT": gettext_noop("Guatemala"),
    "GU": gettext_noop("Guam"),
    "GW": gettext_noop("Guinea-Bissau"),
    "GY": gettext_noop("Guyana"),
    "HK": gettext_noop("Hong Kong SAR China"),
    "HM": gettext_noop("Heard & McDonald Islands"),
    "HN": gettext_noop("Honduras"),
    "HR": gettext_noop("Croatia"),
    "HT": gettext_noop("Haiti"),
    "HU": gettext_noop("Hungary"),
    "ID": gettext_noop("Indonesia"),
    "IE": gettext_noop("Ireland"),
    "IL": gettext_noop("Israel"),
    "IM": gettext_noop("Isle of Man"),
    "IN": gettext_noop("India"),
    "IO": gettext_noop("British Indian Ocean Territory"),
    "IQ": gettext_noop("Iraq"),
    "IR": gettext_noop("Iran"),
    "IS": gettext_noop("Iceland"),
    "IT": gettext_noop("Italy"),
    "JE": gettext_noop("Jersey"),
    "JM": gettext_noop("Jamaica"),
    "JO": gettext_noop("Jordan"),
    "JP": gettext_noop("Japan"),
    "KE": gettext_noop("Kenya"),
    "KG": gettext_noop("Kyrgyzstan"),
    "KH": gettext_noop("Cambodia"),
    "KI": gettext_noop("Kiribati"),
    "KM": gettext_noop("Comoros"),
    "KN": gettext_noop("St. Kitts & Nevis"),
    "KP": gettext_noop("North Korea"),
    "KR": gettext_noop("South Korea"),
    "KW": gettext_noop("Kuwait"),
    "KY": gettext_noop("Cayman Islands"),
    "KZ": gettext_noop("Kazakhstan"),
    "LA": gettext_noop("Laos"),
    "LB": gettext_noop("Lebanon"),
    "LC": gettext_noop("St. Lucia"),
    "LI": gettext_noop("Liechtenstein"),
    "LK": gettext_noop("Sri Lanka"),
    "LR": gettext_noop("Liberia"),
    "LS": gettext_noop("Lesotho"),
    "LT": gettext_noop("Lithuania"),
    "LU": gettext_noop("Luxembourg"),
    "LV": gettext_noop("Latvia"),
    "LY": gettext_noop("Libya"),
    "MA": gettext_noop("Morocco"),
    "MC": gettext_noop("Monaco"),
    "MD": gettext_noop("Moldova"),
    "ME": gettext_noop("Montenegro"),
    "MF": gettext_noop("St. Martin"),
    "MG": gettext_noop("Madagascar"),
    "MH": gettext_noop("Marshall Islands"),
    "MK": gettext_noop("North Macedonia"),
    "ML": gettext_noop("Mali"),
    "MM": gettext_noop("Myanmar (Burma)"),
    "MN": gettext_noop("Mongolia"),
    "MO": gettext_noop("Macao SAR China"),
    "MP": gettext_noop("Northern Mariana Islands"),
    "MQ": gettext_noop("Martinique"),
    "MR": gettext_noop("Mauritania"),
    "MS": gettext_noop("Montserrat"),
    "MT": gettext_noop("Malta"),
    "MU": gettext_noop("Mauritius"),
    "MV": gettext_noop("Maldives"),
    "MW": gettext_noop("Malawi"),
    "MX": gettext_noop("Mexico"),
    "MY": gettext_noop("Malaysia"),
    "MZ": gettext_noop("Mozambique"),
    "NA": gettext_noop("Namibia"),
    "NC": gettext_noop("New Caledonia"),
    "NE": gettext_noop("Niger"),
    "NF": gettext_noop("Norfolk Island"),
    "NG": gettext_noop("Nigeria"),
    "NI": gettext_noop("Nicaragua"),
    "NL": gettext_noop("Netherlands"),
    "NO": gettext_noop("Norway"),
    "NP": gettext_noop("Nepal"),
    "NR": gettext_noop("Nauru"),
    "NU": gettext_noop("Niue"),
    "NZ": gettext_noop("New Zealand"),
    "OM": gettext_noop("Oman"),
    "PA": gettext_noop("Panama"),
    "PE": gettext_noop("Peru"),
    "PF": gettext_noop("French Polynesia"),
    "PG": gettext_noop("Papua New Guinea"),
    "PH": gettext_noop("Philippines"),
    "PK": gettext_noop("Pakistan"),
    "PL": gettext_noop("Poland"),
    "PM": gettext_noop("St. Pierre & Miquelon"),
    "PN": gettext_noop("Pitcairn Islands"),
    "PR": gettext_noop("Puerto Rico"),
    "PS": gettext_noop("Palestinian Territories"),
    "PT": gettext_noop("Portugal"),
    "PW": gettext_noop("Palau"),
    "PY": gettext_noop("Paraguay"),
    "QA": gettext_noop("Qatar"),
    "RE": gettext_noop("Réunion"),
    "RO": gettext_noop("Romania"),
    "RS": gettext_noop("Serbia"),
    "RU": gettext_noop("Russia"),
    "RW": gettext_noop("Rwanda"),
    "SA": gettext_noop("Saudi Arabia"),
    "SB": gettext_noop("Solomon Islands"),
    "SC": gettext_noop("Seychelles"),
    "SD": gettext_noop("Sudan"),
    "SE": gettext_noop("Sweden"),
    "SG": gettext_noop("Singapore"),
    "SH": gettext_noop("St. Helena"),
    "SI": gettext_noop("Slovenia"),
    "SJ": gettext_noop("Svalbard & Jan Mayen"),
    "SK": gettext_noop("Slovakia"),
    "SL": gettext_noop("Sierra Leone"),
    "SM": gettext_noop("San Marino"),
    "SN": gettext_noop("Senegal"),
    "SO": gettext_noop("Somalia"),
    "SR": gettext_noop("Suriname"),
    "ST": gettext_noop("São Tomé & Príncipe"),
    "SV": gettext_noop("El Salvador"),
    "SX": gettext_noop("Sint Maarten"),
    "SY": gettext_noop("Syria"),
    "SZ": gettext_noop("Eswatini"),
    "TC": gettext_noop("Turks & Caicos Islands"),
    "TD": gettext_noop("Chad"),
    "TF": gettext_noop("French Southern Territories"),
    "TG": gettext_noop("Togo"),
    "TH": gettext_noop("Thailand"),
    "TJ": gettext_noop("Tajikistan"),
    "TK": gettext_noop("Tokelau"),
    "TL": gettext_noop("Timor-Leste"),
    "TM": gettext_noop("Turkmenistan"),
    "TN": gettext_noop("Tunisia"),
    "TO": gettext_noop("Tonga"),
    "TR": gettext_noop("Türkiye"),
    "TT": gettext_noop("Trinidad & Tobago"),
    "TV": gettext_noop("Tuvalu"),
    "TW": gettext_noop("Taiwan"),
    "TZ": gettext_noop("Tanzania"),
    "UA": gettext_noop("Ukraine"),
    "UG": gettext_noop("Uganda"),
    "UM": gettext_noop("U.S. Outlying Islands"),
    "US": gettext_noop("United States"),
    "UY": gettext_noop("Uruguay"),
    "UZ": gettext_noop("Uzbekistan"),
    "VA": gettext_noop("Vatican City"),
    "VC": gettext_noop("St. Vincent & Grenadines"),
    "VE": gettext_noop("Venezuela"),
    "VG": gettext_noop("British Virgin Islands"),
    "VI": gettext_noop("U.S. Virgin Islands"),
    "VN": gettext_noop("Vietnam"),
    "VU": gettext_noop("Vanuatu"),
    "WF": gettext_noop("Wallis & Futuna"),
    "WS": gettext_noop("Samoa"),
    "XI": gettext_noop("United Kingdom (Northern Ireland)"),
    "YE": gettext_noop("Yemen"),
    "YT": gettext_noop("Mayotte"),
    "ZA": gettext_noop("South Africa"),
    "ZM": gettext_noop("Zambia"),
    "ZW": gettext_noop("Zimbabwe"),
}

COUNTRY_NAMES = {code: _(name) for code, name in _ENGLISH_NAMES.items()}

# Sorted by the English name, whatever language is active: an order that followed
# LANGUAGE_CODE would make makemigrations see changed choices in every project
# whose language is not English.
COUNTRY_CHOICES = [
    (code, COUNTRY_NAMES[code])
    for code, _name in sorted(_ENGLISH_NAMES.items(), key=lambda item: item[1])
]

# The member states as of 2026, by the code their *addresses* use. VAT IDs use
# the same codes except Greece, whose VAT prefix is EL (see VAT_PREFIXES).
EU_MEMBER_STATES = frozenset(
    "AT BE BG CY CZ DE DK EE ES FI FR GR HR HU IE IT LT LU LV MT NL PL PT RO SE "
    "SI SK".split()
)

# BR-CO-09: a VAT ID starts with the ISO country code of the state that issued
# it. The one exception the rule names is Greece, which uses EL.
VAT_PREFIXES = {"EL": "GR"}

# National VAT ID formats, prefix included, after removing nothing: the value
# reaches the XML as entered, so spaces and dots are refused rather than cleaned.
# Sources: the VIES format table for the member states, the national tax
# authorities for the rest.
VAT_ID_FORMATS = {
    "AT": r"ATU[0-9]{8}",
    "BE": r"BE[01][0-9]{9}",
    "BG": r"BG[0-9]{9,10}",
    "CH": r"CHE[0-9]{9}(MWST|TVA|IVA)?",
    "CY": r"CY[0-9]{8}[A-Z]",
    "CZ": r"CZ[0-9]{8,10}",
    "DE": r"DE[0-9]{9}",
    "DK": r"DK[0-9]{8}",
    "EE": r"EE[0-9]{9}",
    "ES": r"ES[0-9A-Z][0-9]{7}[0-9A-Z]",
    "FI": r"FI[0-9]{8}",
    "FR": r"FR[0-9A-HJ-NP-Z]{2}[0-9]{9}",
    "GB": r"GB([0-9]{9}|[0-9]{12}|GD[0-9]{3}|HA[0-9]{3})",
    "GR": r"EL[0-9]{9}",
    "HR": r"HR[0-9]{11}",
    "HU": r"HU[0-9]{8}",
    "IE": r"IE([0-9]{7}[A-W][A-IW]?|[0-9][A-Z+*][0-9]{5}[A-W])",
    "IT": r"IT[0-9]{11}",
    "LT": r"LT([0-9]{9}|[0-9]{12})",
    "LU": r"LU[0-9]{8}",
    "LV": r"LV[0-9]{11}",
    "MT": r"MT[0-9]{8}",
    "NL": r"NL[0-9]{9}B[0-9]{2}",
    "NO": r"NO[0-9]{9}(MVA)?",
    "PL": r"PL[0-9]{10}",
    "PT": r"PT[0-9]{9}",
    "RO": r"RO[0-9]{2,10}",
    "SE": r"SE[0-9]{10}01",
    "SI": r"SI[0-9]{8}",
    "SK": r"SK[0-9]{10}",
    "XI": r"XI([0-9]{9}|[0-9]{12}|GD[0-9]{3}|HA[0-9]{3})",
}

# What any other country's VAT ID must at least look like: a prefix, then
# letters and digits (plus the + and * Ireland's old format uses), at least one
# of them a digit, since no state issues VAT IDs made of letters alone.
GENERIC_VAT_ID = re.compile(r"[A-Z0-9]{2}(?=[A-Z+*]*[0-9])[0-9A-Z+*]{2,13}")

# Postcode formats and an example to show in the error message. A country listed
# here requires a postcode on every address; any other country accepts one as
# written, or none, since many of them have no postcode system (Ireland's
# Eircode is not required on an invoice address either).
POSTCODE_FORMATS = {
    "AT": (r"[0-9]{4}", "1010"),
    "BE": (r"[0-9]{4}", "1000"),
    "BG": (r"[0-9]{4}", "1000"),
    "CH": (r"[0-9]{4}", "8001"),
    "CY": (r"[0-9]{4}", "1010"),
    "CZ": (r"[0-9]{3} ?[0-9]{2}", "110 00"),
    "DE": (r"[0-9]{5}", "28195"),
    "DK": (r"[0-9]{4}", "1050"),
    "EE": (r"[0-9]{5}", "10111"),
    "ES": (r"[0-9]{5}", "28001"),
    "FI": (r"[0-9]{5}", "00100"),
    "FR": (r"[0-9]{5}", "75001"),
    "GR": (r"[0-9]{3} ?[0-9]{2}", "105 57"),
    "HR": (r"[0-9]{5}", "10000"),
    "HU": (r"[0-9]{4}", "1051"),
    "IS": (r"[0-9]{3}", "101"),
    "IT": (r"[0-9]{5}", "00184"),
    "LI": (r"[0-9]{4}", "9490"),
    "LT": (r"(LT-)?[0-9]{5}", "LT-01100"),
    "LU": (r"(L-)?[0-9]{4}", "L-1111"),
    "LV": (r"(LV-)?[0-9]{4}", "LV-1050"),
    "MT": (r"[A-Z]{3} ?[0-9]{4}", "VLT 1117"),
    "NL": (r"[0-9]{4} ?[A-Z]{2}", "1012 AB"),
    "NO": (r"[0-9]{4}", "0150"),
    "PL": (r"[0-9]{2}-[0-9]{3}", "00-950"),
    "PT": (r"[0-9]{4}-[0-9]{3}", "1100-148"),
    "RO": (r"[0-9]{6}", "010011"),
    "SE": (r"[0-9]{3} ?[0-9]{2}", "111 52"),
    "SI": (r"(SI-)?[0-9]{4}", "1000"),
    "SK": (r"[0-9]{3} ?[0-9]{2}", "811 01"),
}

# ISO 13616 IBAN lengths for the SEPA area. Another country's IBAN is checked for
# its check digits and the general 15 to 34 character range only.
IBAN_LENGTHS = {
    "AD": 24, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24,
    "DE": 22, "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FR": 27, "GB": 22,
    "GI": 23, "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IS": 26, "IT": 27,
    "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MT": 31, "NL": 18,
    "NO": 15, "PL": 28, "PT": 25, "RO": 24, "SE": 24, "SI": 19, "SK": 24,
    "SM": 27, "VA": 22,
}

# The currency a seller in this country accounts for VAT in. Article 230 of the
# VAT Directive wants the VAT amount in that currency: an invoice is either in it,
# or names it as the VAT accounting currency (BT-6) with an exchange rate.
EURO_AREA = frozenset(
    "AD AT BE BG CY DE EE ES FI FR GR HR IE IT LT LU LV MC ME MT NL PT SI SK SM "
    "VA 1A".split()
)
NATIONAL_CURRENCIES = {
    "CH": "CHF", "CZ": "CZK", "DK": "DKK", "GB": "GBP", "HU": "HUF", "IS": "ISK",
    "LI": "CHF", "NO": "NOK", "PL": "PLN", "RO": "RON", "SE": "SEK", "XI": "GBP",
}

CURRENCY_CHOICES = [
    ("EUR", _("Euro")),
    ("CHF", _("Swiss franc")),
    ("CZK", _("Czech koruna")),
    ("DKK", _("Danish krone")),
    ("GBP", _("Pound sterling")),
    ("HUF", _("Hungarian forint")),
    ("ISK", _("Icelandic króna")),
    ("NOK", _("Norwegian krone")),
    ("PLN", _("Polish złoty")),
    ("RON", _("Romanian leu")),
    ("SEK", _("Swedish krona")),
    # Currencies a European seller commonly invoices abroad in. They need a VAT
    # accounting currency (BT-6) and an exchange rate, because VAT is owed in
    # the seller's own currency (Article 230 of the VAT Directive).
    ("AUD", _("Australian dollar")),
    ("CAD", _("Canadian dollar")),
    ("CNY", _("Chinese yuan")),
    ("HKD", _("Hong Kong dollar")),
    ("INR", _("Indian rupee")),
    ("NZD", _("New Zealand dollar")),
    ("SGD", _("Singapore dollar")),
    ("TRY", _("Turkish lira")),
    ("USD", _("US dollar")),
    ("ZAR", _("South African rand")),
]

# VAT rates by country: (valid from, standard rate, reduced rates), newest first.
# A hint, not the law: a standard-rated line whose rate is not listed for the
# seller's country on its tax point gets a warning, never an error, because a
# rate change must not stop anyone from invoicing until this table catches up.
# Checked in December 2026 against the European Parliament's briefing
# EPRS_BRI(2026)782613 (Table 3, from the Commission's Taxes in Europe database
# as of 1 July 2025) and the later changes announced by the national
# authorities: RO 1 Aug 2025, FI and LT 1 Jan 2026, AT 1 Jul 2026. Super-reduced
# and parking rates are included, zero rates and regional rates are not.
# ``manage.py xrechnung_vat_rates`` compares this table with the Commission's
# TEDB; django_xrechnung.tedb lists the deliberate differences.
VAT_RATES = {
    "AT": (
        ("2026-07-01", "20", ("4.9", "10", "13")),
        ("2016-01-01", "20", ("10", "13")),
    ),
    "BE": (("1996-01-01", "21", ("6", "12")),),
    "BG": (("2007-01-01", "20", ("9",)),),
    "CH": (
        ("2024-01-01", "8.1", ("2.6", "3.8")),
        ("2018-01-01", "7.7", ("2.5", "3.7")),
    ),
    "CY": (
        ("2023-07-21", "19", ("3", "5", "9")),
        ("2014-01-13", "19", ("5", "9")),
    ),
    "CZ": (("2024-01-01", "21", ("12",)),),
    "DE": (("2021-01-01", "19", ("7",)), ("2020-07-01", "16", ("5",))),
    "DK": (("1992-01-01", "25", ()),),
    "EE": (
        ("2025-07-01", "24", ("9", "13")),
        ("2025-01-01", "22", ("9", "13")),
        ("2024-01-01", "22", ("5", "9")),
    ),
    "ES": (("2012-09-01", "21", ("4", "10")),),
    "FI": (
        ("2026-01-01", "25.5", ("10", "13.5")),
        ("2024-09-01", "25.5", ("10", "14")),
        ("2013-01-01", "24", ("10", "14")),
    ),
    "FR": (("2014-01-01", "20", ("2.1", "5.5", "10")),),
    "GB": (("2011-01-04", "20", ("5",)),),
    "GR": (
        ("2024-01-01", "24", ("4", "6", "13")),
        ("2016-06-01", "24", ("6", "13")),
    ),
    "HR": (("2013-01-01", "25", ("5", "13")),),
    "HU": (("2012-01-01", "27", ("5", "18")),),
    "IE": (("2021-03-01", "23", ("4.8", "9", "13.5")),),
    "IT": (("2013-10-01", "22", ("4", "5", "10")),),
    "LT": (
        ("2026-01-01", "21", ("5", "12")),
        ("2009-09-01", "21", ("5", "9")),
    ),
    "LU": (("2024-01-01", "17", ("3", "8", "14")),),
    "LV": (("2011-01-01", "21", ("5", "12")),),
    "MT": (
        ("2024-01-01", "18", ("5", "7", "12")),
        ("2004-01-01", "18", ("5", "7")),
    ),
    "NL": (("2019-01-01", "21", ("9",)),),
    "NO": (("2005-01-01", "25", ("12", "15")),),
    "PL": (("2011-01-01", "23", ("5", "8")),),
    "PT": (("2011-01-01", "23", ("6", "13")),),
    "RO": (
        ("2026-08-01", "21", ("11",)),
        # 9 for qualifying housing until 31 July 2026 (Law 141/2025).
        ("2025-08-01", "21", ("9", "11")),
        ("2017-01-01", "19", ("5", "9")),
    ),
    "SE": (("1990-07-01", "25", ("6", "12")),),
    "SI": (("2016-01-01", "22", ("5", "9.5")),),
    "SK": (
        ("2025-01-01", "23", ("5", "19")),
        ("2023-07-01", "20", ("5", "10")),
        ("2011-01-01", "20", ("10",)),
    ),
    "XI": (("2011-01-04", "20", ("5",)),),
}


def country_name(code):
    return COUNTRY_NAMES.get(code, code)


def vat_country(value):
    """The address country a VAT ID's prefix stands for, or None."""
    prefix = (value or "")[:2]
    country = VAT_PREFIXES.get(prefix, prefix)
    if country == "GR" and prefix == "GR":
        return None  # Greek VAT IDs use EL; GR is not a valid prefix (BR-CO-09).
    return country if country in COUNTRY_NAMES else None


def vat_id_error(value):
    """Why ``value`` is not a VAT ID, or None when it looks like one."""
    country = vat_country(value)
    if country is None:
        return _(
            "Start the VAT ID with the country code of the state that issued it, "
            "such as DE or FR; Greece uses EL (BR-CO-09)."
        )
    pattern = VAT_ID_FORMATS.get(country)
    if pattern is None:
        if not GENERIC_VAT_ID.fullmatch(value):
            return _("Enter the VAT ID without spaces or punctuation.")
    elif not re.fullmatch(pattern, value):
        return _(
            "This is not a valid VAT ID for %(country)s. Enter it without spaces "
            "or punctuation."
        ) % {"country": country_name(country)}
    return None


def postcode_error(country, value):
    """Why ``value`` is not a postcode in ``country``, or None."""
    known = POSTCODE_FORMATS.get(country)
    if known is None:
        return None
    pattern, example = known
    if not re.fullmatch(pattern, value or ""):
        return _(
            "Enter a postcode in the format used in %(country)s, such as %(example)s."
        ) % {"country": country_name(country), "example": example}
    return None


def iban_valid(value):
    """ISO 13616: a known length for the country, and check digits that hold."""
    value = (value or "").strip()
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[0-9A-Z]{11,30}", value):
        return False
    length = IBAN_LENGTHS.get(value[:2])
    if length is not None and len(value) != length:
        return False
    digits = "".join(str(int(char, 36)) for char in value[4:] + value[:4])
    return int(digits) % 97 == 1


def accounting_currency(country):
    """The currency VAT is accounted for in, or None where the app does not know."""
    if country in EURO_AREA:
        return "EUR"
    return NATIONAL_CURRENCIES.get(country)


def vat_rates(country, on=None):
    """The VAT rates in force in ``country`` on ``on``, or None where unknown.

    Returns ``(standard, reduced)`` as Decimals: the standard rate and a tuple of
    reduced rates, from the newest entry that had started by then.
    """
    on = on or date.today()
    for since, standard, reduced in VAT_RATES.get(country, ()):
        if on >= date.fromisoformat(since):
            return Decimal(standard), tuple(Decimal(rate) for rate in reduced)
    return None


def standard_rate(country, on=None):
    """The standard VAT rate in ``country`` on ``on``, or None where unknown."""
    rates = vat_rates(country, on)
    return rates[0] if rates else None
