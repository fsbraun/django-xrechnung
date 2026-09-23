"""Frozen, calculated invoice values shared by all output adapters."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True)
class Values:
    values: Mapping[str, Any]

    def __getattr__(self, name):
        try:
            return self.values[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


@dataclass(frozen=True)
class InvoiceSnapshot(Values):
    lines: tuple
    totals: Any


def _frozen_allowances(line):
    """Copy a line's allowances and charges, in the order the adapters must emit them."""
    rows = getattr(line, "allowance_charges", None)
    if rows is None:
        return ()
    if hasattr(rows, "all"):
        rows = rows.all()
    return tuple(
        Values(
            MappingProxyType(
                {
                    name: getattr(row, name)
                    for name in (
                        "is_charge",
                        "amount",
                        "base_amount",
                        "percentage",
                        "reason",
                        "reason_code",
                    )
                }
            )
        )
        for row in rows
    )


def freeze_invoice(invoice, lines=None, totals=None):
    """Copy scalar values; adapters cannot query or mutate the source models."""
    if isinstance(invoice, InvoiceSnapshot):
        return invoice
    if lines is None or totals is None:
        raise TypeError("Supply invoice, lines and calculated totals.")
    values = {
        f.attname: getattr(invoice, f.attname)
        for f in invoice._meta.concrete_fields
        if f.editable
    }
    values.update(
        id=invoice.pk,
        pk=invoice.pk,
        net_amount=totals.net,
        tax_amount=totals.tax,
        total_amount=totals.payable,
    )
    for field in invoice._meta.fields:
        if field.choices:
            values["get_" + field.name + "_display"] = getattr(
                invoice, "get_" + field.name + "_display"
            )()
    values.update(
        document_title=invoice.document_title, is_credit_note=invoice.is_credit_note
    )
    values.setdefault("xml_syntax", "ubl")
    values.setdefault("xml_profile", "xrechnung_3")
    values.setdefault("pdf_mode", "plain")
    reference = invoice.preceding_invoice
    values["preceding_invoice"] = (
        Values(
            MappingProxyType(
                {
                    "invoice_number": reference.invoice_number,
                    "invoice_date": reference.invoice_date,
                }
            )
        )
        if reference
        else None
    )
    frozen_lines = tuple(
        Values(
            MappingProxyType(
                {
                    **{
                        name: getattr(line, name)
                        for name in (
                            "position",
                            "description",
                            "quantity",
                            "unit_code",
                            "unit_price",
                            "tax_category",
                            "tax_rate",
                            "line_total",
                        )
                    },
                    "allowance_charges": _frozen_allowances(line),
                }
            )
        )
        for line in lines
    )
    return InvoiceSnapshot(MappingProxyType(values), frozen_lines, totals)
