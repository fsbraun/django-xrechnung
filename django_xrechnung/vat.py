"""VAT category descriptions, exemption codes and the notices an invoice carries.

What each category requires is not guesswork: it was established by putting real
documents through the pinned validator and recording which rules they broke.

=========  =======  ==========================  ==================================
Category   Rate     Exemption reason / code     Also required
=========  =======  ==========================  ==================================
S          above 0  none                        --
Z          0        **must not have one**       -- (BR-Z-10 rejects a reason)
E          0        reason or code (BR-E-10)    --
AE         0        fixed code and notice       buyer VAT ID (BR-AE-02)
K          0        fixed code, notice          buyer VAT ID (BR-IC-02) and a
                                                delivery address (BR-IC-12)
G          0        fixed code, notice          --
O          none     fixed code and notice       no VAT IDs at all (BR-O-02), and
                                                no other category (BR-O-11/12)
=========  =======  ==========================  ==================================

Z is the trap: it looks like the other zero-rate categories but is the one that
must **not** carry a reason. Treating every zero-rate line as exempt would produce
documents the validator rejects.

O cannot be issued as XRechnung at all: its BR-DE-14 requires a rate on every
breakdown, which EN 16931's BR-O-05 and BR-O-10 forbid for O. The XRechnung profile
refuses it, every other profile accepts it.
"""

import re
from dataclasses import dataclass

from django.utils import translation
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext, pgettext_lazy

from .countries import EU_MEMBER_STATES

# The German wording these notices had before they followed the document
# language, kept for importers. They are what the German catalogue translates
# the notices below to, so a German invoice reads exactly as it did.
REVERSE_CHARGE_REASON = "Steuerschuldnerschaft des Leistungsempfängers (Reverse Charge)"
INTRA_COMMUNITY_REASON = "Steuerfreie innergemeinschaftliche Lieferung"
EXPORT_REASON = "Steuerfreie Ausfuhrlieferung"

# BT-120 when the seller gives no reason of their own: the statement Article 226
# of the VAT Directive asks for, (11a) for reverse charge and (11) for the
# exemptions. Translated, and resolved in the **document's** language when the
# invoice is rendered: the legal text of a document must not depend on the
# language of whoever happened to issue it, but it should be one its reader
# understands.
NOTICES = {
    "AE": pgettext_lazy("VAT notice", "Reverse charge"),
    "K": pgettext_lazy(
        "VAT notice",
        "Exempt intra-Community supply (Article 138 of Directive 2006/112/EC)",
    ),
    "G": pgettext_lazy(
        "VAT notice", "Exempt export (Article 146 of Directive 2006/112/EC)"
    ),
    "O": pgettext_lazy("VAT notice", "Not subject to VAT"),
}

# Presentation only: these reach the PDF template and nothing else. A context is
# used because "Reverse charge" already exists as a category name with a longer
# translation, and a tax line in a narrow table wants the short form.
PDF_LABELS = {
    "S": pgettext_lazy("PDF tax label", "VAT"),
    "Z": pgettext_lazy("PDF tax label", "Zero rate"),
    "E": pgettext_lazy("PDF tax label", "VAT exempt"),
    "AE": pgettext_lazy("PDF tax label", "Reverse charge"),
    "K": pgettext_lazy("PDF tax label", "Intra-community supply"),
    "G": pgettext_lazy("PDF tax label", "Export"),
    "O": pgettext_lazy("PDF tax label", "Not subject to VAT"),
}

# Categories whose breakdown may carry the seller's own reason. Only E requires
# one (or a code); K and G fall back to their notice.
REASON_CATEGORIES = ("E", "K", "G")

# UNTDID VATEX codes (BT-121) for the categories that have exactly one.
EXEMPTION_CODES = {
    "AE": "VATEX-EU-AE",
    "K": "VATEX-EU-IC",
    "G": "VATEX-EU-G",
    "O": "VATEX-EU-O",
}

# Kept for importers: the notices, under their former name.
DEFAULT_REASONS = {key: NOTICES[key] for key in ("AE", "K", "G")}

# The exemption codes an exempt (E) line may cite: the VAT Directive articles of
# the VATEX code list (BR-CL-22), and France's small business exemption. The
# codes for other categories are fixed above, and the remaining national French
# codes belong to a French profile.
_DIRECTIVE_CODES = (
    "79-C 132 132-1A 132-1B 132-1C 132-1D 132-1E 132-1F 132-1G 132-1H 132-1I "
    "132-1J 132-1K 132-1L 132-1M 132-1N 132-1O 132-1P 132-1Q 135-1 143 143-1A "
    "143-1B 143-1C 143-1D 143-1E 143-1F 143-1FA 143-1G 143-1H 143-1I 143-1J "
    "143-1K 143-1L 144 146-1E 148 148-A 148-B 148-C 148-D 148-E 148-F 148-G "
    "151 151-1A 151-1AA 151-1B 151-1C 151-1D 151-1E 153 159 309"
).split()
FRENCH_FRANCHISE = "VATEX-FR-FRANCHISE"


def article(code):
    """``VATEX-EU-132-1I`` -> ``132(1)(i)``; None for a code that is not one."""
    match = re.fullmatch(r"VATEX-EU-([0-9]+)(?:-([0-9]*)([A-Z]*))?", code or "")
    if not match:
        return None
    number, paragraph, point = match.groups()
    return (
        number
        + (f"({paragraph})" if paragraph else "")
        + (f"({point.lower()})" if point else "")
    )


EXEMPTION_CODE_CHOICES = [
    (
        f"VATEX-EU-{code}",
        format_lazy(
            _("{code}: Article {article} of the VAT Directive"),
            code=f"VATEX-EU-{code}",
            article=article(f"VATEX-EU-{code}"),
        ),
    )
    for code in _DIRECTIVE_CODES
] + [
    (
        FRENCH_FRANCHISE,
        format_lazy(
            _("{code}: French small business exemption"), code=FRENCH_FRANCHISE
        ),
    )
]


def code_notice(code):
    """The BT-120 text for an exemption code, in the active language."""
    if code == FRENCH_FRANCHISE:
        return pgettext(
            "VAT notice", "VAT not applicable, Article 293 B of the French General Tax Code"
        )
    return pgettext(
        "VAT notice", "Exempt from VAT under Article %(article)s of Directive 2006/112/EC"
    ) % {"article": article(code)}


def notice(category, language):
    """The default notice for ``category``, in ``language``."""
    with translation.override(language):
        return str(NOTICES[category])


def exemption_details(invoice, category):
    """Return the BT-120/121 values for a VAT breakdown, never a line item.

    Default wording follows the invoice's document language, so the XML and the
    PDF state the same thing in the same words.
    """
    language = getattr(invoice, "document_locale", None) or "de"
    if category == "E":
        code = getattr(invoice, "tax_exemption_code", "") or ""
        reason = invoice.tax_exemption_reason
        if code and not reason:
            with translation.override(language):
                reason = str(code_notice(code))
        details = {"exemption_reason": reason}
        if code:
            details = {"exemption_reason_code": code, **details}
        return details
    if category in {"AE", "O"}:
        # Fixed wording, deliberately. Making AE read tax_exemption_reason was
        # tried and reverted: that field is shared across categories, so on an
        # invoice with both E and AE lines the reverse-charge notice would
        # silently become the E lines' exemption reason — a different legal
        # statement.
        return {
            "exemption_reason_code": EXEMPTION_CODES[category],
            "exemption_reason": notice(category, language),
        }
    if category in {"K", "G"}:
        return {
            "exemption_reason_code": EXEMPTION_CODES[category],
            "exemption_reason": (
                invoice.tax_exemption_reason or notice(category, language)
            ),
        }
    # S carries no reason, and Z must not carry one at all (BR-Z-10).
    return {}


# Northern Ireland stays in the EU's VAT area for goods, not for services.
_EU_FOR_GOODS = EU_MEMBER_STATES | {"XI"}


@dataclass(frozen=True)
class Suggestion:
    category: str
    #: Why, in a sentence the person deciding can check against their case.
    explanation: str


def suggest_category(
    seller_country, buyer_country, *, supply, buyer_vat_id="", business=None
):
    """The VAT category the general EU rules point to, or None.

    ``supply`` is ``"goods"`` or ``"services"``. ``business`` says whether the
    buyer is a taxable person; left out, a buyer with a VAT ID counts as one.
    Pass it for a company outside the EU, which usually has no VAT ID. A suggestion, never a decision:
    special rules decide many real cases (domestic reverse charge such as §13b
    UStG, services tied to land, events, transport, distance sales above the OSS
    threshold), and only the seller knows which apply. None means the app has no
    rule for this case, which is every seller outside the EU.
    """
    if supply not in {"goods", "services"}:
        raise ValueError("supply must be 'goods' or 'services'")
    if business is None:
        business = bool((buyer_vat_id or "").strip())
    area = _EU_FOR_GOODS if supply == "goods" else EU_MEMBER_STATES
    if seller_country not in area:
        return None
    if buyer_country == seller_country:
        return Suggestion("S", _("A domestic supply is taxed at the seller's rate."))
    if buyer_country in area:
        if not business:
            return Suggestion(
                "S",
                _(
                    "A supply to a consumer in another member state is taxed at the "
                    "seller's rate, or the buyer's rate under the One-Stop Shop "
                    "once the EU-wide threshold is exceeded."
                ),
            )
        if supply == "goods":
            return Suggestion(
                "K",
                _(
                    "Goods sent to a business in another member state are an exempt "
                    "intra-Community supply (Article 138)."
                ),
            )
        return Suggestion(
            "AE",
            _(
                "A service to a business in another member state is taxed where "
                "the buyer is, and the buyer accounts for the VAT (Articles 44 "
                "and 196)."
            ),
        )
    if supply == "goods":
        return Suggestion(
            "G",
            _("Goods leaving the EU are an exempt export (Article 146)."),
        )
    if business:
        return Suggestion(
            "O",
            _(
                "A service to a business outside the EU is taxed where the buyer "
                "is, so it is not subject to EU VAT (Article 44)."
            ),
        )
    return Suggestion(
        "S",
        _(
            "A service to a consumer outside the EU is generally taxed at the "
            "seller's rate (Article 45), with exceptions for some services."
        ),
    )
