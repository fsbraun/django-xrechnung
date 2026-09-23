Be paid by direct debit or card
===============================

By default an invoice asks for a SEPA credit transfer and names the account to pay
into. Two other means are supported, and the payment means code decides which
details the invoice must carry.

SEPA direct debit
-----------------

.. code-block:: python

   invoice.payment_means_code = "59"
   invoice.mandate_reference = "MANDAT-2026-1"        # BT-89
   invoice.creditor_identifier = "DE98ZZZ09999999999" # BT-90
   invoice.debited_account = "DE89370400440532013000" # BT-91
   invoice.save()

All three are required at finalization, and the debited account must be a valid
German IBAN. No account to pay *into* is needed — you are collecting, not being
paid — so ``payment_account`` is not required for a direct debit.

BT-90 has no element of its own in EN 16931: the creditor identifier travels as a
seller identification with ``schemeID="SEPA"``, which is where a recipient looks
for it.

Card payment
------------

.. code-block:: python

   invoice.payment_means_code = "48"
   invoice.card_account_number = "************1234"   # BT-87
   invoice.card_holder_name = "E. Müller"             # BT-88
   invoice.save()

.. warning::

   **Only the masked tail of the card number may be stored.** At most six digits
   are accepted anywhere in the value, so ``************1234`` and ``1234`` are
   fine and a full card number is refused.

   That check runs on ``clean()``, not only at finalization, so a full number
   cannot reach the database even on a draft nobody ever issues. This application
   is not somewhere card credentials are kept, and it should not be made into one
   by accident.

Switching means
---------------

The required details follow the code, so an invoice cannot promise a direct debit
and then supply only a transfer account. Changing ``payment_means_code`` changes
which fields finalization insists on; values belonging to the other means are left
in place but not written into the document.
