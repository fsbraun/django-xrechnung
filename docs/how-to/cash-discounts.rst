Offer a discount for early payment (Skonto)
===========================================

A cash discount lets the buyer deduct a percentage when they pay within a number
of days of the invoice date: "2 % Skonto bei Zahlung innerhalb von 14 Tagen". Add
one row per discount; graded terms take several rows.

.. code-block:: python

   from decimal import Decimal
   from django_xrechnung.models import XRechnungCashDiscount

   XRechnungCashDiscount.objects.create(invoice=invoice, days=7, percentage=Decimal("3"))
   XRechnungCashDiscount.objects.create(invoice=invoice, days=14, percentage=Decimal("2"))

In the admin, use the **Cash discounts** section of a draft. The payable amount does
not change: a discount is an offer, and the buyer decides whether to take it.

What the documents say
----------------------

EN 16931 has no element for a cash discount. XRechnung defines a fixed syntax
inside the payment terms (BT-20) instead, rule BR-DE-18, and the app writes it for
you, ahead of your own payment terms:

.. code-block:: text

   #SKONTO#TAGE=7#PROZENT=3.00#
   #SKONTO#TAGE=14#PROZENT=2.00#
   Zahlbar innerhalb von 30 Tagen.

The recipient's software reads those lines; a person reads the PDF, which states
each discount with its deadline and the resulting amount:

.. code-block:: text

   Bei Zahlung bis 16.09.2026: 3.00 % Skonto (3.57 EUR), Zahlbetrag 115.43 EUR

Factur-X output carries the same lines, which is also what ZUGFeRD recommends.

A discount on part of the amount
--------------------------------

When the discount does not apply to the whole payable amount, for example not to
shipping, give the amount it does apply to:

.. code-block:: python

   XRechnungCashDiscount.objects.create(
       invoice=invoice, days=14, percentage=Decimal("2"), base_amount=Decimal("100.00")
   )

The line then ends in ``#BASISBETRAG=100.00#``, and the PDF says which amount the
percentage is taken from.

What finalization checks
------------------------

- The percentage is between 0.01 and 99.99, the days at least 1, and each number of
  days appears once per invoice.
- A base amount does not exceed the payable amount.
- When the invoice has a due date, every discount period ends on or before it.
- A credit note offers no discount. A corrected invoice copies the original's
  discounts; a credit note does not.
- For XRechnung output, your own payment terms and instalment notes contain no
  line starting with ``#`` and no text between two ``#``. BR-DE-18 would read
  either as a malformed discount and the validator would reject the invoice.

Discounts are locked with the rest of the invoice once it is finalized. The JSON
write API does not accept them yet; use the admin or Python.
