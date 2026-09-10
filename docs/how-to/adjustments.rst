Create a credit note or corrected invoice
===========================================

Use this workflow for a finalized invoice already stored in this application.
It creates a separate document and preserves the original XML and PDF.

Choose the document
-------------------

A **credit note (381)** specifies the amount credited to the buyer. Keep quantities,
prices, VAT, and totals positive: the document type expresses the credit direction.
The copied lines initially credit the full invoice; edit or remove lines for a
partial credit. This is a seller-issued credit note, not buyer-issued self-billing.

A **corrected invoice (384)** contains the complete corrected invoice values,
not just the difference from the original. Review all copied fields and lines.
Both types require a reason and refer to a finalized invoice or corrected invoice;
credit notes cannot themselves be selected as a preceding invoice.

Create and review in admin
--------------------------

1. Open the finalized invoice and follow **Create credit note or corrected invoice**.
   Alternatively select one invoice in the list and choose the action of that name.
2. Choose the type, enter a new unique document number, issue date, and reason.
   The date must not precede the referenced invoice's date.
3. Submit **Create draft**. Review the copied parties, reference, service date,
   quantities, prices, and VAT rates on the new draft.
4. Supply current payment instructions. The helper clears the due date for both
   types. For credit notes it also clears the account, account name, and terms:
   enter the refund recipient's German IBAN and a refund due date or terms.
5. Use the ordinary review and finalization workflow, then download the XML and PDF.

Creating the draft requires invoice view/add/change and line-item add/change
permissions, plus access to the original invoice. Finalization separately requires
invoice change and finalize permissions. The new draft inherits the original's
owner. Seller defaults are not reapplied.

Python integration
------------------

.. code-block:: python

   from datetime import date
   from django_xrechnung.services import create_adjustment, finalize_invoice

   credit = create_adjustment(
       original,  # A saved, finalized invoice accessible to your caller.
       invoice_number="CN-2026-001",
       invoice_date=date(2026, 9, 10),
       invoice_type="381",  # Use "384" for a corrected invoice.
       adjustment_reason="Returned items",
   )
   # Review/edit the copied lines before finalization.
   credit.payment_account = "DE02120300000000202051"  # Replace with actual refund IBAN.
   credit.payment_account_name = "Refund recipient"
   credit.due_date = date(2026, 10, 10)
   credit.save()
   credit = finalize_invoice(credit)

The helper reads the persisted source, copies editable business data and lines
atomically, and returns a saved draft with recalculated totals. It does not copy
stored artifacts or issue the new document. Python callers enforce authorization.

References and limits
---------------------

XML includes the preceding invoice number and issue date in ``BillingReference``
and the reason in ``Note``. Credit notes use the UBL ``CreditNote`` document,
``CreditNoteLine``, and ``CreditedQuantity``; corrected invoices use UBL ``Invoice``.
The PDF shows the document type, reason, original reference, and positive credit
amount or invoice payable amount. Downloads remain immutable after finalization.

The app does not track settlement, automatically cancel the source, prevent total
credits exceeding its value, or choose an accounting treatment. Review prior
adjustments through ``original.adjustments.all()`` before issuing another document.
External invoice references and adjustments to credit notes are outside this workflow.

For the syntax, see the `UBL credit-note reference
<https://docs.peppol.eu/poacc/billing/3.0/syntax/ubl-creditnote/tree/>`_ and
`preceding-invoice reference rule
<https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-peppol/DE-R-026/>`_.
Finalization uses this application's pinned XRechnung KoSIT rules.

CII output carries the same type codes, preceding-invoice reference, dates and
reason through its CII binding. Adjustments inherit syntax/profile/PDF selections
from their source, but remain editable drafts until finalized. See
:doc:`output-formats` to select a different supported format on the new draft.
