Fill an invoice from your own models
====================================

Your project has the real data — orders, time entries, subscriptions — and this
app has no business reaching into it. Describe your lines as plain values and hand
them over; they are copied onto the draft as ordinary invoice lines.

.. code-block:: python

   from decimal import Decimal
   from django_xrechnung.line_sources import SourceLine, materialize_lines

   materialize_lines(
       invoice,
       [
           SourceLine(
               description="Beratung",
               quantity=Decimal("2"),
               unit_price=Decimal("50"),
               unit_code="HUR",
               source_id="ORD-99:A-1",     # which record this came from
               source_version="1",         # which revision of it was billed
           ),
       ],
       source_type="shop.Order",
   )

For anything recurring, an adapter on your own model reads better. Anything with a
``get_invoice_lines()`` method works — you implement nothing of ours:

.. code-block:: python

   class Order(models.Model):
       ...

       def get_invoice_lines(self):
           for line in self.lines.all():
               yield SourceLine(
                   description=line.label,
                   quantity=line.hours,
                   unit_price=line.rate,
                   unit_code="HUR",
                   source_id=f"{self.reference}:{line.sku}",
                   source_version=str(line.revision),
               )

   materialize_lines(invoice, order, source_type="shop.Order")

VAT category and rate
---------------------

A line is standard rated unless it says otherwise. Without a ``tax_rate``, a
standard-rated line takes the standard rate of the seller's country on the
invoice's service date, and any other category takes 0. A line can also leave
its category to :ref:`the EU rules <suggest-a-category>`, if it says whether it
is goods or services:

.. code-block:: python

   SourceLine(
       description="Wartung",
       unit_price=Decimal("50"),
       tax_category="",       # suggest one for these parties
       supply="services",     # or "goods"
   )

For a German seller and a French company with a VAT ID, that line becomes
reverse charge (AE) at 0. When no category can be suggested, for a seller
outside the EU, or no standard rate is known, the whole source is refused.

.. versionchanged:: 0.7.0

   ``tax_rate`` used to default to 19. It now defaults to None, which still
   means 19 for a German seller.

Lines are copied, not referenced
--------------------------------

This is the part worth understanding. The invoice line is a **copy**. Nothing links
it back to your order except two strings recording where it came from.

If an invoice line pointed at an order line, editing that order two years from now
would change what an already-issued invoice says — and the document would stop
being a record of what was sent. So ``source_id`` and ``source_version`` are plain
text, deliberately, and no foreign key to your models exists or will.

The trail is still there: ``source_version`` records which revision you billed, so
a later change to that record shows up as a difference rather than silently
rewriting the past.

Allowances
----------

A source line can carry its own discounts and surcharges:

.. code-block:: python

   from django_xrechnung.line_sources import SourceAllowance

   SourceLine(
       description="Mit Rabatt",
       unit_price=Decimal("100"),
       allowance_charges=(
           SourceAllowance(amount=Decimal("10"), reason="Treuerabatt"),
       ),
   )

See :doc:`allowances` for what these mean on the finished document.

What it refuses
---------------

- An invoice that **already has lines**, unless you pass ``replace=True``. Calling
  twice by accident would otherwise double the invoice.
- A **finalized** invoice, like every other edit.
- A source that produces **no lines**, or yields anything other than
  ``SourceLine`` values.

Everything happens in one transaction. A source that fails halfway leaves no
partial lines, and a failed ``replace=True`` puts the original lines back rather
than leaving the invoice empty.

Afterwards they are ordinary invoice lines: edit them, add allowances, issue the
invoice. Nothing downstream needs to know where they came from.
