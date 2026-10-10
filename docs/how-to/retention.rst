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

In Germany, invoices are kept for eight years (§147 AO, §14b UStG, as amended by
the Bürokratieentlastungsgesetz IV from 2025). The period does not start on the
invoice date but at the end of the calendar year in which the document was issued
or received, so an invoice issued at any point in 2017 may go from 1 January 2026.
Comparing whole years, not dates, is what gets that right:

.. code-block:: python

   from datetime import date

   from django_xrechnung.inbound_models import ReceivedDocument
   from django_xrechnung.models import XRechnungInvoice
   from django_xrechnung.retention import retire

   RETENTION_YEARS = 8
   # The newest calendar year whose period has fully run out.
   last_expired_year = date.today().year - RETENTION_YEARS - 1

   expired = XRechnungInvoice.objects.filter(
       status="finalized", finalized_at__year__lte=last_expired_year
   ).exclude(pk__in=held_invoice_ids)
   for invoice in expired.iterator():
       retire(invoice)

   received = ReceivedDocument.objects.filter(
       received_at__year__lte=last_expired_year
   ).exclude(pk__in=held_receipt_ids)
   for document in received.iterator():
       retire(document)

``finalized_at`` is when the document was issued, which is never earlier than its
invoice date, so counting from it errs on the side of keeping.

The period is extended for as long as the tax assessment it belongs to is still
open, for example during an audit or an appeal (§147 Abs. 3 Satz 5 AO). The app
has no notion of that; ``held_invoice_ids`` and ``held_receipt_ids`` stand for
whatever your application uses to record such holds. A date alone is never enough
to decide that a document may go.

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

Locking documents in storage
----------------------------

The guards above are the application's promise not to change an issued document.
Anyone with access to the storage or the database can get past them, and the hashes
in the database prove nothing to someone who could have changed both. The GoBD ask
for documents that cannot be altered, not merely ones that are not, which is a
property of the storage: write-once (WORM) storage, or an archive system audited
for it.

On S3, or an S3-compatible store that supports it, that is Object Lock in
compliance mode: until the date set on an object, its stored version cannot be
overwritten or deleted, by anyone, the account root included. Create the bucket with
Object Lock enabled (which also turns on versioning), then set the date as each
document is written by subclassing the django-storages backend:

.. code-block:: python

   # myproject/storage.py
   from datetime import date

   from storages.backends.s3 import S3Storage

   RETENTION_YEARS = 8


   class LockedS3Storage(S3Storage):
       """Write every object under Object Lock until its retention period ends."""

       def get_object_parameters(self, name):
           params = super().get_object_parameters(name)
           # The period runs from the end of the year the document was written.
           until = date(date.today().year + RETENTION_YEARS, 12, 31)
           params.update(
               ObjectLockMode="COMPLIANCE",
               ObjectLockRetainUntilDate=f"{until.isoformat()}T23:59:59Z",
           )
           return params

.. code-block:: python

   # settings.py
   DJANGO_XRECHNUNG = {"ARTIFACTS": {"STORAGE": "archive"}}

   STORAGES = {
       "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
       "archive": {
           "BACKEND": "myproject.storage.LockedS3Storage",
           "OPTIONS": {"bucket_name": "invoices-archive"},
       },
       "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
   }

Use a bucket of its own: every object written to it is locked, and compliance mode
cannot be lifted early, so nothing else should share it. Try the setup in compliance
mode with a short date first. A mistake there is locked in for the full period.

Some things work differently under the lock:

- **Retiring.** On a versioned bucket, ``retire()`` does not remove the locked
  version: deleting an object without naming a version adds a delete marker, and the
  data stays in the bucket until its lock runs out. The row is retired as usual, and
  downloads answer ``410 Gone``. To have the storage remove the data as well, add a
  lifecycle rule that expires noncurrent versions. S3 applies it only once the lock
  has run out.
- **Holds.** An S3 legal hold (``put_object_legal_hold``) keeps a version beyond its
  lock date until the hold is lifted, which is the storage-side counterpart of the
  holds above.
- **Files left by a failed issuance** are locked like any other, so the sweep above
  can mark them deleted but cannot remove them early. They are few, and they cost
  only storage.

Check your retention obligations before deleting anything. Eight years is the period
for invoices in Germany since 2025, but the period that applies to you, when it
starts and whether it has been extended, is a question for your accountant, not for
this documentation.
