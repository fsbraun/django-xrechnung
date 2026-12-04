Why invoices have a finalization step
=====================================

A draft is editable working data. It can be incomplete while the user gathers
recipient details and adds lines. Issuing it requires a stronger guarantee: the
stored data, validated XML, and printable PDF must describe the same invoice.

Finalization reloads the persisted invoice and lines under a database transaction
lock. It checks required fields and supported business cases, reconciles totals,
freezes the calculated invoice values, serializes the selected UBL/CII XML,
runs the local KoSIT validator, and renders the PDF with
WeasyPrint. Only when these steps succeed does it store both documents, the
validation report, validator label, and finalization timestamp together.
A failure leaves the invoice as a draft.

The PDF and XML serve different readers. XML is the structured electronic invoice;
the PDF is a human-readable rendering of the same data. The PDF is generated
from the same frozen invoice values and calculated totals as the XML. In hybrid
mode, the PDF embeds the validated XML as a Factur-X file. That mode verifies the
attachment and metadata, confirms that the embedded XML is byte for byte the
validated document, and, where veraPDF is configured, checks PDF/A-3b conformance
before committing the issued artifacts.

Finalized invoices are immutable through the supported model, admin, and view
interfaces. Repeating finalization returns the stored artifacts. Downloads do
not rerender them, so template, font, or settings changes cannot silently change
an already issued document. Raw database writes bypass these application guards.

Seller defaults follow the same principle of preserving invoice data: values are
copied into a new draft, not linked to a live seller profile. Changing settings
therefore does not rewrite old drafts or issued documents.

Validation runs locally and provides evidence of conformance to the pinned rules.
It does not transmit the invoice, confirm delivery, or implement an archival
workflow. Those remain responsibilities of the integrating application.

Corrections preserve the original and create a separately numbered, linked document.
See :doc:`../how-to/adjustments`. Issuing a credit note or corrected invoice does
not change the source status or automatically reconcile an accounting ledger.
