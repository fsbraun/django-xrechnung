Attach a supporting document
============================

An invoice can carry supporting documents (BG-24) — a timesheet, a delivery note,
a spreadsheet of line detail. Each entry needs a reference; the document itself is
optional.

Embed a file
------------

.. code-block:: python

   from django.core.files.base import ContentFile
   from django_xrechnung.models import XRechnungAttachment

   XRechnungAttachment.objects.create(
       invoice=invoice,
       reference="ANL-1",                       # BT-122, always required
       description="Stundennachweis",           # BT-123
       file=ContentFile(pdf_bytes, "nachweis.pdf"),   # BT-125
       mime_type="application/pdf",
       filename="nachweis.pdf",
   )

The file is base64-encoded into the XML, which is why both the type and the size
are limited. Permitted types are PDF, PNG, JPEG, CSV, XLSX and ODS — the set
XRechnung allows — and anything else is refused here rather than sent and rejected
at the far end. The ceiling is 10 MB, because the validator has to parse whatever
is embedded.

Point at one instead
--------------------

.. code-block:: python

   XRechnungAttachment.objects.create(
       invoice=invoice,
       reference="ANL-2",
       external_uri="https://example.org/nachweis.pdf",   # BT-124
   )

.. warning::

   The URL is recorded and written into the invoice exactly as given. **It is never
   retrieved.** Fetching a URL found in invoice data would make issuing an invoice
   depend on someone else's server being up, and would turn this application into
   something that makes requests on behalf of whoever supplied the data. A test
   asserts that issuance opens no external URLs.

   That also means nobody here has checked that the link works, or that it will
   still work when the recipient opens it.

A reference on its own
----------------------

A reference and a description, with no file and no URL, is a complete and valid
entry — useful when the document travels separately and you only need to name it.

What the recipient sees
-----------------------

UBL writes ``cac:AdditionalDocumentReference``, with the bytes in
``cbc:EmbeddedDocumentBinaryObject`` or the link in ``cac:ExternalReference``. CII
writes ``ram:AdditionalReferencedDocument`` with ``ram:AttachmentBinaryObject``.
Attachments of a finalized invoice cannot be added, changed or removed.
