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

REVERSE_CHARGE_REASON = "Steuerschuldnerschaft des Leistungsempfängers (Reverse Charge)"
INTRA_COMMUNITY_REASON = "Steuerfreie innergemeinschaftliche Lieferung"
EXPORT_REASON = "Steuerfreie Ausfuhrlieferung"

PDF_LABELS = {
    "S": "Umsatzsteuer",
    "Z": "Nullsatz",
    "E": "Umsatzsteuerbefreit",
    "AE": "Reverse Charge",
    "K": "Innergemeinschaftliche Lieferung",
    "G": "Ausfuhrlieferung",
}

# The categories whose breakdown carries a reason the seller has to supply.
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
        # Fixed wording, as it has been since reverse charge was added: the reason
        # is a statement of law rather than something a seller phrases per invoice.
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
