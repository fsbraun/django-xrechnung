"""How a parsed snapshot reads as an invoice: labels and dates, never new values.

Amounts, quantities and rates are passed through exactly as the sender asserted
them. Only codes gain a readable label and dates a locale-aware form; anything
that is not recognised is shown as it was received.
"""

from datetime import datetime

from django.utils.translation import gettext_lazy as _

from .codelists import unit_label

DOCUMENT_TYPES = {
    "326": _("Partial invoice"),
    "380": _("Invoice"),
    "381": _("Credit note"),
    "384": _("Corrected invoice"),
    "386": _("Prepayment invoice"),
    "389": _("Self-billed invoice"),
}
TAX_CATEGORIES = {
    "S": _("Standard rated"),
    "Z": _("Zero rated"),
    "E": _("Exempt from VAT"),
    "AE": _("Reverse charge"),
    "K": _("Intra-community supply"),
    "G": _("Export, VAT not charged"),
    "O": _("Outside the scope of VAT"),
}
PAYMENT_MEANS = {
    "10": _("Cash"),
    "30": _("Credit transfer"),
    "48": _("Card payment"),
    "49": _("Direct debit"),
    "58": _("SEPA credit transfer"),
    "59": _("SEPA direct debit"),
}
# CII says VA/FC, UBL names the tax scheme.
TAX_ID_SCHEMES = {"VA": _("VAT ID"), "VAT": _("VAT ID"), "FC": _("Tax ID")}
TOTALS = [
    ("line_net", _("Sum of lines")),
    ("allowance", _("Allowances")),
    ("charge", _("Charges")),
    ("net", _("Net amount")),
    ("tax", _("Tax amount")),
    ("gross", _("Total amount")),
    ("prepaid", _("Already paid")),
    ("rounding", _("Rounding")),
]


def as_date(value):
    """A date for ISO (UBL) or YYYYMMDD (CII format 102) text, else the text itself."""
    if isinstance(value, str):
        for pattern in ("%Y-%m-%d", "%Y%m%d"):
            try:
                return datetime.strptime(value.strip(), pattern).date()
            except ValueError:
                continue
    return value


def _dict(values, key):
    value = values.get(key)
    return value if isinstance(value, dict) else {}


def _rows(values, key):
    value = values.get(key)
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _party(values, key):
    party = _dict(values, key)
    return {
        **party,
        "tax_identifiers": [
            {
                "label": TAX_ID_SCHEMES.get(row.get("scheme"), row.get("scheme") or ""),
                "value": row.get("value"),
            }
            for row in _rows(party, "tax_identifiers")
            if row.get("value")
        ],
    }


def _tax(row):
    return {
        **row,
        "category_label": TAX_CATEGORIES.get(row.get("category"), row.get("category")),
    }


def invoice_display(parsed):
    """Template context for one snapshot; tolerant of anything a snapshot lacks."""
    parsed = parsed if isinstance(parsed, dict) else {}
    payment = _dict(parsed, "payment")
    amounts = _dict(parsed, "amounts")
    notes = parsed.get("notes") if isinstance(parsed.get("notes"), list) else []
    return {
        "number": parsed.get("number"),
        "type": parsed.get("type"),
        "type_known": parsed.get("type") in DOCUMENT_TYPES,
        "type_label": DOCUMENT_TYPES.get(parsed.get("type"), DOCUMENT_TYPES["380"]),
        "currency": parsed.get("currency") or "",
        "issue_date": as_date(parsed.get("issue_date")),
        "service_date": as_date(parsed.get("service_date")),
        "due_date": as_date(payment.get("due_date") or parsed.get("due_date")),
        "buyer_reference": parsed.get("buyer_reference"),
        "preceding_number": parsed.get("preceding_number"),
        "preceding_date": as_date(parsed.get("preceding_date")),
        "notes": [note for note in [parsed.get("note"), *notes] if note],
        "supplier": _party(parsed, "supplier"),
        "buyer": _party(parsed, "buyer"),
        "lines": [
            {**_tax(line), "unit_label": unit_label(line.get("unit")) or ""}
            for line in _rows(parsed, "lines")
        ],
        "taxes": [_tax(row) for row in _rows(parsed, "taxes")],
        "totals": [
            {"key": key, "label": label, "value": amounts[key]}
            for key, label in TOTALS
            if amounts.get(key) is not None
        ],
        "due": amounts.get("due"),
        "payment": {
            **payment,
            "means_label": PAYMENT_MEANS.get(payment.get("means"), payment.get("means")),
        },
        "unmodeled_count": len(parsed.get("unmodeled") or []),
    }
