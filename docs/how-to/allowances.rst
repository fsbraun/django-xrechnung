Discount or surcharge a line
============================

A line can carry any number of discounts and surcharges — allowances and charges,
in the language of the standard. An allowance takes money off the line, a charge
adds it on, and the result is the line's net amount, which is what the VAT
breakdown and the invoice totals are built from.

.. note::

   These belong to a line and inherit its VAT category and rate. Allowances and
   charges that apply to the whole document, and that carry a VAT category of
   their own, are not yet supported. See :doc:`../reference/supported-invoices`.

Add one
-------

.. code-block:: python

   from decimal import Decimal

   from django_xrechnung.models import XRechnungLineAllowanceCharge

   XRechnungLineAllowanceCharge.objects.create(
       line=line,
       amount=Decimal("10.00"),
       reason="Treuerabatt",
   )

The line's net amount and the invoice totals are recalculated as soon as this is
saved, the same way they are when you edit the line itself. In the admin, open the
line from **XRechnung Line Items** — allowances and charges are edited there rather
than on the invoice page, because the invoice page edits lines and Django's admin
does not nest one inline inside another.

To add a surcharge instead, set ``is_charge=True``:

.. code-block:: python

   XRechnungLineAllowanceCharge.objects.create(
       line=line,
       is_charge=True,
       amount=Decimal("5.00"),
       reason="Eilzuschlag",
   )

``amount`` is always positive. Which direction it moves the line is decided by
``is_charge``, not by the sign, and an invoice that tries to store a negative
amount is rejected.

Say why
-------

Every allowance and charge needs a ``reason``, a ``reason_code``, or both; the
standard requires it (BR-42 and BR-44) so the recipient can tell what was applied.
Saving one with neither raises ``ValidationError``.

The codes come from UNTDID 5189 for allowances and UNTDID 7161 for charges. The
app does not check membership of those lists yet, so a code it does not recognise
is passed through to the validator, which does.

Show the calculation
--------------------

When a discount is a percentage of something, record both and the reader can
follow the arithmetic:

.. code-block:: python

   XRechnungLineAllowanceCharge.objects.create(
       line=line,
       amount=Decimal("10.00"),
       base_amount=Decimal("100.00"),
       percentage=Decimal("10"),
       reason="Treuerabatt",
   )

``amount`` must equal ``base_amount`` times ``percentage``, rounded to the cent,
or the save is rejected — a stated calculation that does not produce the stated
amount is worse than no calculation at all. A ``percentage`` without a
``base_amount`` is rejected for the same reason. Both stay optional: an amount on
its own is a complete allowance.

What it changes
---------------

For a line of 2 × 50.00 with a 10.00 allowance and a 5.00 charge:

.. list-table::
   :header-rows: 1

   * - Amount
     - Value
   * - Quantity × unit price
     - 100.00
   * - Less allowances (BT-136)
     - −10.00
   * - Plus charges (BT-141)
     - +5.00
   * - Line net amount (BT-131)
     - 95.00

The 95.00 is what enters the VAT breakdown under the line's own category and rate,
so a discounted line is taxed on the discounted amount. Both syntaxes carry the
individual allowances and charges, not just the net: UBL writes a
``cac:AllowanceCharge`` on the line, CII a ``ram:SpecifiedTradeAllowanceCharge``.
The PDF lists them under the line.

Limits
------

A line's net amount cannot go below zero. Allowances larger than the line are
refused when the invoice is finalized, naming the line, because none of the target
syntaxes express a negative line net in the scenario this app supports.

Credit notes and corrected invoices copy the allowances and charges of the invoice
they adjust, along with the lines, since an adjustment restates the original
document. See :doc:`adjustments`.
