"""Signals a host project can hang its own work on, with stated guarantees.

Two moments, and the difference between them matters more than the names:

``invoice_finalizing``
    Inside the issuing transaction, before a number is allocated and before
    anything is rendered. A receiver that raises **stops the issuance**: nothing is
    stored, no number is spent, the draft stays a draft. This is the hook for
    refusing to issue — a credit check, an approval that has not happened, a host
    rule this app knows nothing about. It is also where a host can set its own
    ``invoice_number``, because allocation has not run yet.

``invoice_finalized``
    After the transaction commits, through ``transaction.on_commit``. By then the
    invoice **is issued**: the XML exists, the number is spent, the evidence is
    stored. A receiver cannot undo any of that, and one that raises does not try —
    the exception is logged and the remaining receivers still run, because
    reporting failure to a caller whose invoice was issued successfully would be a
    lie.

``document_received``
    After an inbound receipt is committed, with the same post-commit semantics.

.. warning::

   **``invoice_finalized`` is not a delivery queue.** ``on_commit`` callbacks run
   in the process that committed, and are lost if it dies between the commit and
   the callback. That is acceptable for cache invalidation or a log line. It is
   not acceptable for "email the invoice to the customer" or "submit it to a
   provider", which need work that survives a crash and can be retried. Record a
   durable row in the hook and let a worker act on it.
"""

import logging

from django.db import transaction
from django.dispatch import Signal

logger = logging.getLogger(__name__)

# Sent inside the issuing transaction. Receivers may raise to prevent issuance.
# Arguments: invoice, lines, totals.
invoice_finalizing = Signal()

# Sent after commit. The invoice is issued and cannot be taken back.
# Arguments: invoice.
invoice_finalized = Signal()

# Sent after an inbound receipt commits. Arguments: receipt.
document_received = Signal()


def send_blocking(signal, sender, **kwargs):
    """Dispatch so that a receiver's exception propagates and aborts the caller.

    Django's ``send()`` already does this; the wrapper exists so the call site
    reads as the deliberate choice it is, next to ``send_after_commit`` below.
    """
    return signal.send(sender=sender, **kwargs)


def send_after_commit(signal, sender, *, using=None, **kwargs):
    """Dispatch once the surrounding transaction commits, never raising.

    A failing receiver is logged and the others still run. The work this signal
    announces has already happened, so there is nothing to roll back and nobody to
    usefully report an error to.
    """

    def dispatch():
        for receiver, response in signal.send_robust(sender=sender, **kwargs):
            if isinstance(response, Exception):
                logger.exception(
                    "django-xrechnung: %s receiver %r failed after commit; the "
                    "invoice or receipt it refers to is unaffected.",
                    getattr(signal, "name", signal),
                    getattr(receiver, "__qualname__", receiver),
                    exc_info=response,
                )

    transaction.on_commit(dispatch, using=using)
