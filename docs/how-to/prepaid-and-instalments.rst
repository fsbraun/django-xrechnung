Record a deposit or a payment plan
==================================

Two related things an invoice often has to say: part of it is already paid, and
the rest arrives in stages.

Something already paid
----------------------

Set ``prepaid_amount`` (BT-113) to what the buyer has already handed over — a
deposit, an advance, a payment on account:

.. code-block:: python

   invoice.prepaid_amount = Decimal("19.00")
   invoice.save()

The amount due drops by that much; the VAT does not move. Paying early does not
change what is owed in tax, it changes what is left to transfer. So an invoice of
100.00 net plus 19.00 VAT with 19.00 prepaid still reports 19.00 of VAT, a
tax-inclusive total of 119.00, and 100.00 payable.

The prepaid amount cannot exceed the tax-inclusive total, and what remains must be
positive — an invoice with nothing left to pay is refused at finalization.

Rounding to a whole unit
------------------------

``rounding_amount`` (BT-114) is a signed adjustment, under one currency unit either
way, for rounding the amount due:

.. code-block:: python

   invoice.rounding_amount = Decimal("-0.40")   # 119.00 becomes 118.60

Anything of a whole unit or more is rejected, because that is not rounding.

Paying in instalments
---------------------

.. code-block:: python

   from django_xrechnung.models import XRechnungInstalment

   XRechnungInstalment.objects.create(
       invoice=invoice, due_date=date(2026, 10, 9),
       amount=Decimal("59.50"), note="Anzahlung",
   )
   XRechnungInstalment.objects.create(
       invoice=invoice, due_date=date(2026, 10, 23), amount=Decimal("59.50"),
   )

The instalments must add up to exactly the amount payable, and finalization refuses
the invoice if they do not, naming both figures. A schedule that does not add up is
worse than none at all: the recipient reads it as instructions and pays the wrong
total. Note that the schedule divides what is *payable* — so with a prepaid amount,
it divides what is left, not the tax-inclusive total.

.. note::

   **Instalments are text, not structured data, and that is deliberate.**

   EN 16931 has no instalment schedule. Asked directly, the pinned validator
   answers ``[UBL-CR-459] A UBL invoice should not include the PaymentTerms
   Amount`` and ``[UBL-CR-463] ... the PaymentTerms PaymentDueDate``: those
   elements fall outside the semantic model. Emitting them anyway would produce
   documents that look right here and are rejected elsewhere.

   So the schedule is written into the payment terms (BT-20), which is the one
   place the standard provides and the place a human reads anyway. Your own
   payment terms are kept and the schedule is appended to them. The invoice's own
   due date (BT-9) is unaffected.

What the recipient sees
-----------------------

The PDF summary gains a gross line, a "Bereits gezahlt" line and a rounding line
when those amounts exist, above the amount due; an invoice with none of them reads
exactly as it did before. The schedule appears with the payment terms.
