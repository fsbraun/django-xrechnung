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
is deliberate: nothing in normal operation should remove them. Retirement is an
explicit, scheduled act, and ``django_xrechnung.retention`` is the only supported
way to perform it.

Most retention keeps the record and discards the document. ``retire()`` deletes the
stored files and clears the paths, leaving the row, its hashes and its evidence
manifest: the invoice still attests that it was issued and what it contained.

.. code-block:: python

   from datetime import date, timedelta

   from django_xrechnung.models import XRechnungInvoice
   from django_xrechnung.retention import retire

   expired = XRechnungInvoice.objects.filter(
       status="finalized", invoice_date__lt=date.today() - timedelta(days=365 * 10)
   )
   for invoice in expired.iterator():
       retire(invoice)

Clearing the paths is the half that matters and the half that is easy to skip.
A row still pointing at a file that has been deleted cannot be told apart from one
whose storage has broken, and a download of it would be a server error. After
``retire()`` the row points at nothing, and downloads answer ``410 Gone``.

``retire()`` is idempotent, and works the same for ``ReceivedDocument`` and
``ValidationAttempt``.

When even the row must go, ``delete_record()`` removes it, files included, past the
guards that otherwise forbid it. It refuses to orphan anything: a receipt's attempts
go with it, and an invoice a credit note still references raises ``ProtectedError``
rather than leaving the adjustment pointing nowhere.

.. code-block:: python

   from django_xrechnung.retention import delete_record

   delete_record(invoice)

Files left behind by a failed issuance
--------------------------------------

Documents are written to storage before the invoice is marked finalized, so a
failure between the two leaves files that no row refers to. The invoice stays a
draft and can be finalized again, which writes new files; the earlier ones are
unreferenced. They are harmless but they are not free, and nothing removes them
automatically.

Every file an invoice or receipt still refers to is named by one of the fields in
the table above, so anything in the storage that no row names can be swept:

.. code-block:: python

   from django_xrechnung.models import ReceivedDocument, ValidationAttempt, XRechnungInvoice
   from django_xrechnung.retention import ARTIFACT_FIELDS

   referenced = set()
   for model in (XRechnungInvoice, ReceivedDocument, ValidationAttempt):
       for field in ARTIFACT_FIELDS[model.__name__]:
           referenced.update(
               model.objects.exclude(**{field: ""}).values_list(field, flat=True)
           )

Compare that against a listing of the storage before deleting anything, and do it
when nothing is being issued: a file written moments ago may not have a row yet.

Check your retention obligations before deleting anything. Ten years is the common
period for invoices in Germany, but the period that applies to you, and when it starts,
is a question for your accountant, not for this documentation.
