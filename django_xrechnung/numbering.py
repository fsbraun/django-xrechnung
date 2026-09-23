"""Allocating invoice numbers so a committed sequence has no gaps and no repeats.

Gap-free means something narrower than it sounds: consecutive numbers among the
invoices that were actually *committed* for a seller, series and year. An attempt
that fails rolls its number back with the rest of its transaction, so the number is
never spent; an invoice that is issued and later cancelled keeps its number, because
it existed.

The allocation has to happen inside the finalization transaction and before the
document is rendered, since the number is part of the XML and the PDF. That is also
why it cannot be moved somewhere cheaper: there is no point in the sequence after
rendering at which a number could be assigned without re-rendering.

PostgreSQL is the platform this is proven on. SQLite has no row-level locking, so
two writers there serialise on the whole database or fail; the concurrency tests
skip on SQLite for that reason rather than passing vacuously.
"""

from django.core.exceptions import ValidationError
from django.db import models, router
from django.utils.translation import gettext_lazy as _

# The series that carries numbers from before series existed, and the ones a caller
# supplies by hand. Kept as a real series so every invoice has one.
LEGACY_SERIES_CODE = "LEGACY"


def legacy_series(using=None):
    """The seller-less series that manual and pre-existing numbers belong to."""
    from .models import InvoiceNumberSeries

    using = using or router.db_for_write(InvoiceNumberSeries)
    series, _created = InvoiceNumberSeries.objects.using(using).get_or_create(
        seller=None,
        code=LEGACY_SERIES_CODE,
        defaults={
            "name": "Legacy and manually numbered invoices",
            # Never used to generate anything, so the pattern only has to be valid.
            "pattern": "{code}-{year}-{counter:04d}",
            "resets_yearly": True,
        },
    )
    return series


def series_for(invoice, using=None):
    """The series an invoice draws from, or None when nothing applies.

    An explicit series on the invoice wins. Otherwise the seller's default is used.
    A seller with no default, or no seller at all, means the caller is numbering by
    hand and none is returned.
    """
    from .models import InvoiceNumberSeries

    if invoice.series_id:
        return invoice.series
    if not invoice.seller_id:
        return None
    using = using or router.db_for_write(InvoiceNumberSeries)
    return (
        InvoiceNumberSeries.objects.using(using)
        .filter(seller_id=invoice.seller_id, is_default=True)
        .first()
    )


def allocate_number(series, on_date, using):
    """Take the next number from ``series``. Call inside the issuing transaction.

    Locks the counter row for this series and year, so a second connection waits
    here rather than reading the same value. The lock is held until the surrounding
    transaction commits, which is the whole point: the number is not spent until the
    invoice that uses it exists.
    """
    from .models import InvoiceNumberCounter

    year = on_date.year if series.resets_yearly else 0
    # get_or_create cannot lock a row that does not exist yet, so create first and
    # lock second. A concurrent creator loses the unique constraint race and its
    # get() below finds the winner's row.
    InvoiceNumberCounter.objects.using(using).get_or_create(
        series=series, year=year, defaults={"next_value": 1}
    )
    counter = (
        InvoiceNumberCounter.objects.using(using)
        .select_for_update()
        .get(series=series, year=year)
    )
    value = counter.next_value
    counter.next_value = value + 1
    counter.save(using=using, update_fields=["next_value", "updated_at"])
    return series.format_number(value, year or on_date.year)


def assign_number(invoice, using):
    """Give ``invoice`` its issued number, if it does not already have one.

    Returns the number. A caller that supplied one keeps it: that is the manual
    path, and it deliberately does not touch any counter, so hand-numbering an
    invoice cannot create a gap in an automatic series.
    """
    from .models import XRechnungInvoice

    if invoice.invoice_number:
        # Supplied by the caller, or set by an invoice_finalizing receiver. Write it
        # down either way: finalization refreshes the invoice from the database
        # afterwards, so a number only held in memory would silently vanish.
        models.QuerySet.update(
            XRechnungInvoice.objects.using(using).filter(pk=invoice.pk),
            invoice_number=invoice.invoice_number,
        )
        return invoice.invoice_number

    series = series_for(invoice, using)
    if series is None:
        raise ValidationError(
            {
                "invoice_number": _(
                    "Supply an invoice number, or give the invoice a seller with a "
                    "default number series."
                )
            }
        )
    number = allocate_number(series, invoice.invoice_date, using)
    # Written straight to the row: the invoice is locked by the caller, and
    # save() would recalculate totals that were already settled.
    models.QuerySet.update(
        XRechnungInvoice.objects.using(using).filter(pk=invoice.pk),
        invoice_number=number,
        series=series,
    )
    invoice.invoice_number = number
    invoice.series = series
    return number
