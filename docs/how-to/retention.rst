Keep and retire stored documents
================================

German invoicing requires issued invoices and received originals to be kept, in the
form they were issued or received, for the statutory retention period. This app keeps
them as files and never rewrites them; deciding how long to keep them, and removing
them afterwards, is the integrating application's job.

Where the documents are
-----------------------

Nothing is stored in the database except hashes and the path of each file:

.. list-table::
   :header-rows: 1

   * - Model
     - Files
   * - ``XRechnungInvoice``
     - ``xml``, ``pdf``, ``validation_report``, ``hybrid_report``
   * - ``ReceivedDocument``
     - ``original``
   * - ``ValidationAttempt``
     - ``report``, ``extracted_xml``

Each is a Django ``FileField`` on the configured artifact storage, so the ordinary
tools apply: point the storage at object storage, back it up, replicate it, or move
old objects to colder tiers without touching the database.

``xml_sha256``, ``pdf_sha256``, ``report_sha256``, ``sha256`` and
``extracted_xml_sha256`` stay in the database. They are what the evidence manifest
attests, so a file can always be checked against the record of what was issued.

Verifying that a document is still what was issued
--------------------------------------------------

.. code-block:: python

   import hashlib

   from django_xrechnung.artifacts import read_artifact

   assert hashlib.sha256(read_artifact(invoice.xml)).hexdigest() == invoice.xml_sha256

A mismatch means the file changed after issuance, or storage returned something else.
The application never rewrites an issued file, so treat it as an incident.

Retiring documents
------------------

Finalized invoices and receipt evidence cannot be deleted through the models, which
is deliberate: nothing in normal operation should remove them. Retiring documents
after the retention period is an explicit, deliberate act, and it is yours to
schedule. Delete the files first and the rows second, so a partial run leaves rows
pointing at missing files rather than files nobody can find:

.. code-block:: python

   from datetime import date, timedelta

   from django_xrechnung.models import XRechnungInvoice

   expired = XRechnungInvoice.objects.filter(
       status="finalized", invoice_date__lt=date.today() - timedelta(days=365 * 10)
   )
   for invoice in expired.iterator():
       for field in ("xml", "pdf", "validation_report", "hybrid_report"):
           stored = getattr(invoice, field)
           if stored:
               stored.delete(save=False)

Downloads of an invoice whose files have been retired answer ``410 Gone`` rather than
failing, so a retired invoice reads as deliberately removed and not as a broken one.

Check your retention obligations before deleting anything. Ten years is the common
period for invoices in Germany, but the period that applies to you, and when it starts,
is a question for your accountant, not for this documentation.
