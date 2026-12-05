"""Frozen, calculated invoice values shared by all output adapters."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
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


def _frozen_attachments(invoice):
    """Copy each attachment, reading embedded bytes once, here.

    The adapters must not reach into storage while serializing: a frozen snapshot
    is supposed to be everything the document needs.
    """
    from .artifacts import read_artifact

    rows = getattr(invoice, "attachments", None)
    if rows is None or getattr(invoice, "pk", None) is None:
        return ()
    if hasattr(rows, "all"):
        rows = rows.all()
    frozen = []
    for row in rows:
        values = {
            name: getattr(row, name)
            for name in ("reference", "description", "external_uri", "mime_type", "filename")
        }
        values["content"] = read_artifact(row.file) if row.file else None
        frozen.append(Values(MappingProxyType(values)))
    return tuple(frozen)


def _frozen_instalments(invoice):
    rows = getattr(invoice, "instalments", None)
    if rows is None or getattr(invoice, "pk", None) is None:
        return ()
    if hasattr(rows, "all"):
        rows = rows.all()
    return tuple(
        Values(
            MappingProxyType(
                {name: getattr(row, name) for name in ("due_date", "amount", "note")}
            )
        )
        for row in rows
    )


def _frozen_cash_discounts(invoice, totals):
    """Copy each cash discount with what it means for this invoice.

    The deadline and the amount saved are worked out here, once, so the PDF states
    exactly the terms the XML lines encode.
    """
    from .rules import money

    rows = getattr(invoice, "cash_discounts", None)
    if rows is None or getattr(invoice, "pk", None) is None:
        return ()
    if hasattr(rows, "all"):
        rows = rows.all()
    frozen = []
    for row in rows:
        base = row.base_amount if row.base_amount is not None else totals.payable
        amount = money(base * row.percentage / 100)
        frozen.append(
            Values(
                MappingProxyType(
                    {
                        "days": row.days,
                        "percentage": row.percentage,
                        "base_amount": row.base_amount,
                        "pay_by": invoice.invoice_date + timedelta(days=row.days),
                        "amount": amount,
                        "payable": totals.payable - amount,
                    }
                )
            )
        )
    return tuple(frozen)


def cash_discount_lines(discounts):
    """The BR-DE-18 lines for BT-20, each closed by the line break the rule requires."""
    return "".join(
        f"#SKONTO#TAGE={row.days}#PROZENT={row.percentage:.2f}#"
        + (f"BASISBETRAG={row.base_amount:.2f}#" if row.base_amount is not None else "")
        + "\n"
        for row in discounts
    )


def payment_terms_text(terms, instalments):
    """The payment terms a document carries, with any schedule appended.

    BT-20 is where a schedule can live, because EN 16931 has no instalment
    elements; see ``XRechnungInstalment``. The caller's own terms come first and
    are never replaced.
    """
    if not instalments:
        return terms
    lines = [
        "{date}: {amount}{note}".format(
            date=row.due_date.isoformat(),
            amount=f"{row.amount:.2f}",
            note=f" ({row.note})" if row.note else "",
        )
        for row in instalments
    ]
    schedule = "Zahlungsplan:\n" + "\n".join(lines)
    return f"{terms}\n{schedule}" if terms else schedule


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
            # The label itself, still lazy: get_FOO_display() would resolve it in
            # whatever language is active now, but the PDF has to show it in the
            # document's language, which is only set while the PDF is rendered.
            value = getattr(invoice, field.attname)
            values["get_" + field.name + "_display"] = dict(field.flatchoices).get(
                value, value
            )
    values.update(
        document_title=invoice.document_title,
        is_credit_note=invoice.is_credit_note,
        has_delivery_address=invoice.has_delivery_address,
    )
    # An instalment schedule has no structured home in EN 16931, so it is folded
    # into the payment terms text here, once, for every adapter to use.
    values["attachments"] = _frozen_attachments(invoice)
    instalments = _frozen_instalments(invoice)
    values["instalments"] = instalments
    values["payment_terms"] = payment_terms_text(
        values.get("payment_terms", ""), instalments
    )
    # Two forms of the same terms: payment_terms is what a person reads, and the
    # note is BT-20 as the XML carries it, with the machine-readable discount
    # lines first. Templates keep printing payment_terms, never the # syntax.
    discounts = _frozen_cash_discounts(invoice, totals)
    values["cash_discounts"] = discounts
    values["payment_terms_note"] = cash_discount_lines(discounts) + values["payment_terms"]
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
    # An invoice not subject to VAT must not state any VAT ID (BR-O-02); the
    # adapters leave them out on this flag rather than each deciding again.
    values["outside_scope"] = any(line.tax_category == "O" for line in lines)
    # BT-111, converted once here so the XML and the PDF show the same amount.
    from .rules import accounting_tax

    values.setdefault("tax_currency", "")
    values.setdefault("tax_exchange_rate", None)
    values["tax_in_accounting_currency"] = accounting_tax(
        Values(MappingProxyType(values)), totals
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
