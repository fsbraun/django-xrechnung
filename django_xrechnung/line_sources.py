"""Filling an invoice from a host's own models, without coupling the two.

A host has the real data — orders, time entries, subscriptions — and this app has
no business reaching into it. So a host describes its lines as plain values and
hands them over; the lines are then **copied** onto the draft as ordinary invoice
lines, and everything downstream treats them like any other.

Copying is the point, not an implementation detail. If an invoice line pointed at
an order line, editing that order two years later would change what an issued
invoice says, and the document would stop being a record of what was sent. Each
copied line keeps the identity and version of what it came from, so the trail back
to the host survives without the document depending on it.

A host implements nothing of ours: it yields :class:`SourceLine` values, which are
plain data. Anything with a ``get_invoice_lines()`` method works, as does any
iterable of ``SourceLine``.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.utils.translation import gettext_lazy as _


@dataclass(frozen=True)
class SourceAllowance:
    """A discount or surcharge the host wants on one line."""

    amount: Decimal
    is_charge: bool = False
    reason: str = ""
    reason_code: str = ""
    base_amount: Decimal | None = None
    percentage: Decimal | None = None


@dataclass(frozen=True)
class SourceLine:
    """One invoice line as the host describes it.

    ``source_id`` and ``source_version`` are the provenance. The identifier says
    which host record this came from; the version says which revision of it was
    billed, so a later change to that record shows up as a difference rather than
    silently rewriting history.
    """

    description: str
    unit_price: Decimal
    quantity: Decimal = Decimal("1")
    unit_code: str = "C62"
    tax_category: str = "S"
    tax_rate: Decimal = Decimal("19")
    source_id: str = ""
    source_version: str = ""
    allowance_charges: tuple = field(default_factory=tuple)


def _lines_from(source):
    """Accept an adapter object or a plain iterable, and reject anything else."""
    if hasattr(source, "get_invoice_lines"):
        source = source.get_invoice_lines()
    try:
        lines = list(source)
    except TypeError as exc:
        raise ValidationError(
            _("A line source must be iterable or define get_invoice_lines().")
        ) from exc
    for line in lines:
        if not isinstance(line, SourceLine):
            raise ValidationError(
                _("A line source must yield SourceLine values, not %(kind)s.")
                % {"kind": type(line).__name__}
            )
    return lines


def materialize_lines(invoice, source, *, source_type="", replace=False, using=None):
    """Copy ``source``'s lines onto ``invoice`` as ordinary invoice lines.

    ``source_type`` labels where they came from, conventionally ``"app.Model"``.
    Pass ``replace=True`` to discard the invoice's existing lines first; without it
    an invoice that already has lines is refused, so calling twice cannot quietly
    double an invoice.

    Returns the created lines. It all happens in one transaction, and the ordinary
    line rules apply: totals recalculate, and a finalized invoice refuses.
    """
    from .models import (
        XRechnungInvoice,
        XRechnungLineAllowanceCharge,
        XRechnungLineItem,
    )

    lines = _lines_from(source)
    if not lines:
        raise ValidationError(_("The line source produced no lines."))

    using = using or invoice._state.db or router.db_for_write(
        XRechnungInvoice, instance=invoice
    )
    created = []
    with transaction.atomic(using=using):
        parent = (
            XRechnungInvoice.objects.using(using).select_for_update().get(pk=invoice.pk)
        )
        if parent.status == XRechnungInvoice.Status.FINALIZED:
            raise ValidationError(
                _("Finalized invoices cannot be filled from a source.")
            )

        existing = XRechnungLineItem.objects.using(using).filter(invoice=parent)
        if existing.exists():
            if not replace:
                raise ValidationError(
                    _(
                        "This invoice already has lines. Pass replace=True to "
                        "rebuild them from the source."
                    )
                )
            for line in existing:
                line.delete(using=using)

        for position, source_line in enumerate(lines, start=1):
            line = XRechnungLineItem.objects.using(using).create(
                invoice=parent,
                position=position,
                description=source_line.description,
                quantity=source_line.quantity,
                unit_code=source_line.unit_code,
                unit_price=source_line.unit_price,
                tax_category=source_line.tax_category,
                tax_rate=source_line.tax_rate,
                source_type=source_type,
                source_id=source_line.source_id,
                source_version=source_line.source_version,
            )
            for row in source_line.allowance_charges:
                XRechnungLineAllowanceCharge.objects.using(using).create(
                    line=line,
                    amount=row.amount,
                    is_charge=row.is_charge,
                    reason=row.reason,
                    reason_code=row.reason_code,
                    base_amount=row.base_amount,
                    percentage=row.percentage,
                )
            created.append(line)
    invoice.refresh_from_db()
    return created
