Run your own code when an invoice is issued
===========================================

Two signals, and the difference between them is the whole point: one can stop an
issuance, the other cannot undo one.

Refuse to issue
---------------

``invoice_finalizing`` fires inside the issuing transaction, before a number is
allocated and before anything is rendered. A receiver that raises stops the
issuance:

.. code-block:: python

   from django.dispatch import receiver
   from django_xrechnung.hooks import invoice_finalizing

   @receiver(invoice_finalizing)
   def require_approval(sender, invoice, lines, totals, **kwargs):
       if totals.payable > Decimal("10000") and not approved(invoice):
           raise ValidationError("Invoices over 10,000 need approval first.")

Nothing is stored, no number is spent, and the draft stays a draft. This is where
a host rule this application knows nothing about belongs — a credit check, an
approval step, a spending limit.

Because it runs before allocation, it is also where a host can impose its own
numbering: set ``invoice.invoice_number`` and that number is used as it stands.

React to an issued invoice
--------------------------

``invoice_finalized`` fires after the transaction commits. By then the invoice
**is** issued — the XML exists, the number is spent, the evidence is stored:

.. code-block:: python

   from django_xrechnung.hooks import invoice_finalized

   @receiver(invoice_finalized)
   def queue_for_sending(sender, invoice, **kwargs):
       OutgoingMail.objects.create(invoice=invoice)   # durable row, not an email

A receiver here cannot undo the issuance, and one that raises does not try: the
exception is logged, the remaining receivers still run, and the caller is not told
the issuance failed — because it did not.

.. warning::

   **This is not a delivery queue.** ``on_commit`` callbacks run in the process
   that committed and are lost if it dies in between. That is fine for
   invalidating a cache or writing a log line. It is not fine for "email this to
   the customer" or "submit it to the provider", which have to survive a crash and
   be retryable.

   Write a durable row in the hook and let a worker act on it, as above. A hook
   that sends the mail itself will one day silently not send it.

Receiving documents
-------------------

``document_received`` fires after an inbound receipt commits, with the same
post-commit semantics. It announces genuinely new documents only: ingestion is
idempotent, so re-submitting the same bytes does not fire it again.

.. code-block:: python

   from django_xrechnung.hooks import document_received

   @receiver(document_received)
   def notify_purchasing(sender, receipt, **kwargs):
       Notification.objects.create(receipt=receipt)

Summary
-------

.. list-table::
   :header-rows: 1

   * - Signal
     - When
     - A receiver that raises
   * - ``invoice_finalizing``
     - inside the transaction, before numbering and rendering
     - stops the issuance; nothing is stored
   * - ``invoice_finalized``
     - after commit
     - is logged; the invoice stays issued
   * - ``document_received``
     - after commit
     - is logged; the receipt stays stored
