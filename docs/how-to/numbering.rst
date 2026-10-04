Number invoices automatically
=============================

An invoice can be numbered by hand, as it always could, or take the next number
from a series when it is issued. Both work; leaving ``invoice_number`` empty is
what asks for a number.

Set up a series
---------------

.. code-block:: python

   from django_xrechnung.models import InvoiceNumberSeries

   InvoiceNumberSeries.objects.create(
       seller=seller,
       code="RE",
       pattern="{code}-{year}-{counter:04d}",   # RE-2026-0001
       resets_yearly=True,
       is_default=True,
   )

The pattern accepts ``{code}``, ``{year}`` and ``{counter}``, and ``{counter}``
supports the usual formatting, so ``{counter:04d}`` pads to four digits. A series
that restarts each year must include ``{year}`` — without it, January would return
the counter to 1 and reissue last year's numbers, so that combination is refused.

One series per seller can be the default. That is enforced by a database
constraint rather than a check in ``save()``, because two requests could otherwise
pass the check at the same moment.

Issue an invoice
----------------

Leave the number empty and it is assigned at finalization:

.. code-block:: python

   invoice = create_draft({"seller": seller, "invoice_number": "", ...})
   finalize_invoice(invoice)
   invoice.invoice_number      # "RE-2026-0001"

Supply one and it is used as it stands, and **no counter is touched**, so
hand-numbering an invoice can never leave a hole in an automatic series.

What gap-free means here
------------------------

Numbers are consecutive among the invoices that were actually **committed**, per
seller, per series, per year. Specifically:

- A failed issuance releases its number. If validation or rendering fails, the
  whole transaction rolls back, the counter with it, and the next invoice takes
  the number that attempt would have used.
- An issued invoice keeps its number for good, including one later credited or
  corrected. It existed, so its number is spent.
- Issuing the same invoice twice returns the original number and does not advance
  the counter.

The number is allocated inside the issuing transaction and **before** anything is
rendered, because the number is part of the XML and the PDF. The counter row stays
locked until that transaction commits, which is what makes the guarantee hold when
two people issue at once.

.. note::

   **This is proven on PostgreSQL.** SQLite has no row-level locking, so two
   concurrent writers there serialise on the whole database or fail outright. The
   concurrency tests skip on SQLite rather than passing without having tested
   anything. If you issue invoices from more than one process, use PostgreSQL.

Upgrading
---------

Invoice numbers used to be globally unique. They now have to be unique within
their series, and invoices that belong to no series keep the old global
uniqueness — a second constraint exists purely to preserve it, because SQL does
not compare two NULL series with each other.

Migration 0024 puts every existing numbered invoice into a legacy series so that
guarantee is unbroken. It says nothing about which legal entity issued them; see
:doc:`multiple-sellers` for that.
