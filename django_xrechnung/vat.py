"""VAT category descriptions and document-level exemption reasons.

What each category requires is not guesswork: it was established by putting real
documents through the pinned validator and recording which rules they broke.

=========  ====  ==========================  ==================================
Category   Rate  Exemption reason            Also required
=========  ====  ==========================  ==================================
S          7/19  none                        --
Z          0     **must not have one**       -- (BR-Z-10 rejects a reason)
E          0     required (BR-E-10)          --
AE         0     required (BR-AE-10)         buyer VAT ID (BR-AE-02)
K          0     required (BR-IC-10)         buyer VAT ID (BR-IC-02) and a
                                             delivery address (BR-IC-12)
G          0     required (BR-G-10)          --
=========  ====  ==========================  ==================================

Z is the trap: it looks like the other zero-rate categories but is the one that
must **not** carry a reason. Treating every zero-rate line as exempt would produce
documents the validator rejects.
"""

from django.utils.translation import pgettext_lazy

# Reasons reach BT-120 in the issued XML, so they are deliberately **not**
# translated: the legal text of a document must not depend on the language of
# whoever happened to trigger issuance. A seller who needs different wording
# sets tax_exemption_reason on the invoice, which is stored with it.
REVERSE_CHARGE_REASON = "Steuerschuldnerschaft des Leistungsempfängers (Reverse Charge)"
INTRA_COMMUNITY_REASON = "Steuerfreie innergemeinschaftliche Lieferung"
EXPORT_REASON = "Steuerfreie Ausfuhrlieferung"

# Presentation only: these reach the PDF template and nothing else, so unlike the
# reasons above they follow the document's language. A context is used because
# "Reverse charge" already exists as a category name with a longer translation,
# and a tax line in a narrow table wants the short form.
PDF_LABELS = {
    "S": pgettext_lazy("PDF tax label", "VAT"),
    "Z": pgettext_lazy("PDF tax label", "Zero rate"),
    "E": pgettext_lazy("PDF tax label", "VAT exempt"),
    "AE": pgettext_lazy("PDF tax label", "Reverse charge"),
    "K": pgettext_lazy("PDF tax label", "Intra-community supply"),
    "G": pgettext_lazy("PDF tax label", "Export"),
}

# Categories whose breakdown must carry a reason the seller supplies.
REASON_CATEGORIES = ("E", "K", "G")


# UNTDID VATEX codes for the categories that have a standard one.
EXEMPTION_CODES = {"AE": "VATEX-EU-AE", "K": "VATEX-EU-IC", "G": "VATEX-EU-G"}

# Used when the seller gives no reason of their own. AE has always worked this way;
# K and G require a reason, so validation asks for one rather than relying on these.
DEFAULT_REASONS = {
    "AE": REVERSE_CHARGE_REASON,
    "K": INTRA_COMMUNITY_REASON,
    "G": EXPORT_REASON,
}


def exemption_details(invoice, category):
    """Return the BT-120/121 values for a VAT breakdown, never a line item."""
    if category == "E":
        return {"exemption_reason": invoice.tax_exemption_reason}
    if category == "AE":
        # Fixed wording, deliberately. Making this read tax_exemption_reason was
        # tried and reverted: that field is shared across categories, so on an
        # invoice with both E and AE lines the reverse-charge notice would silently
        # become the E lines' exemption reason — a different legal statement.
        # Per-recipient wording needs a field of its own, not this one.
        return {
            "exemption_reason_code": EXEMPTION_CODES["AE"],
            "exemption_reason": REVERSE_CHARGE_REASON,
        }
    if category in {"K", "G"}:
        return {
            "exemption_reason_code": EXEMPTION_CODES[category],
            "exemption_reason": (
                invoice.tax_exemption_reason or DEFAULT_REASONS[category]
            ),
        }
    # S carries no reason, and Z must not carry one at all (BR-Z-10).
    return {}
