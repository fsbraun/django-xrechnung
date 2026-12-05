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

    ``tax_rate`` left as None takes the standard rate of the seller's country on
    the invoice's tax point for a standard-rated line, and 0 for any other.
    ``tax_category`` left empty takes what :func:`django_xrechnung.vat.suggest_category`
    suggests for the invoice's parties; that needs ``supply``, ``"goods"`` or
    ``"services"``. The suggestion follows the general EU rules only, so a host
    that knows better passes the category itself.
    """

    description: str
    unit_price: Decimal
    quantity: Decimal = Decimal("1")
    unit_code: str = "C62"
    tax_category: str = "S"
    tax_rate: Decimal | None = None
    supply: str = ""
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


def _tax_of(invoice, line, position):
    """The line's VAT category and rate, filling in what the host left open."""
    from .countries import country_name, standard_rate
    from .rules import tax_point
    from .vat import suggest_category

    category = line.tax_category
    if not category:
        if line.supply not in {"goods", "services"}:
            raise ValidationError(
                _(
                    "Line %(position)s: give a VAT category, or say whether it is "
                    "goods or services so one can be suggested."
                )
                % {"position": position}
            )
        suggestion = suggest_category(
            invoice.supplier_country,
            invoice.buyer_country,
            supply=line.supply,
            buyer_vat_id=invoice.buyer_vat_id,
        )
        if suggestion is None:
            raise ValidationError(
                _(
                    "Line %(position)s: no VAT category can be suggested for a "
                    "seller in %(country)s. Give it."
                )
                % {"position": position, "country": country_name(invoice.supplier_country)}
            )
        category = suggestion.category
    rate = line.tax_rate
    if rate is None:
        if category != "S":
            rate = Decimal("0")
        else:
            rate = standard_rate(invoice.supplier_country, tax_point(invoice))
            if rate is None:
                raise ValidationError(
                    _(
                        "Line %(position)s: give the VAT rate; the standard rate "
                        "in %(country)s is not known here."
                    )
                    % {
                        "position": position,
                        "country": country_name(invoice.supplier_country),
                    }
                )
    return category, rate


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
            category, rate = _tax_of(parent, source_line, position)
            line = XRechnungLineItem.objects.using(using).create(
                invoice=parent,
                position=position,
                description=source_line.description,
                quantity=source_line.quantity,
                unit_code=source_line.unit_code,
                unit_price=source_line.unit_price,
                tax_category=category,
                tax_rate=rate,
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
