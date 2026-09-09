"""VAT category descriptions and document-level exemption reasons."""

REVERSE_CHARGE_REASON = "Steuerschuldnerschaft des Leistungsempfängers (Reverse Charge)"
PDF_LABELS = {"S": "Umsatzsteuer", "E": "Umsatzsteuerbefreit", "AE": "Reverse Charge"}


def exemption_details(invoice, category):
    """Return the BT-120/121 values for a VAT breakdown, never a line item."""
    if category == "E":
        return {"exemption_reason": invoice.tax_exemption_reason}
    if category == "AE":
        return {
            "exemption_reason_code": "VATEX-EU-AE",
            "exemption_reason": REVERSE_CHARGE_REASON,
        }
    return {}
