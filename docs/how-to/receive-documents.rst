Receive documents in your Django project
===========================================

Receipt ingestion preserves incoming files separately from outgoing invoices.
Use the Python services, the ``receive_document`` management command, or the
Django admin upload to receive and review invoices. All three use the same service.

After upgrading the package, run ``python manage.py migrate``. The receiving
process needs Linux or macOS for isolated processing and resource limits. macOS
cannot cap a process's memory, so there the CPU, time, file-size and output
limits apply but the 512 MB memory limit does not. Receive untrusted documents
in production on Linux. Configure
the pinned KoSIT installation as described in :doc:`install` to validate supported
UBL and CII XRechnung documents. Missing Java or KoSIT leaves a retained, retryable receipt.

For Factur-X validation and extraction of XML attachments from PDFs, install the
optional dependencies alongside your package version:

.. code-block:: console

   python -m pip install 'django-xrechnung[inbound]'

The extra pins the CII reader, PDF extractor and Factur-X rules. It uses the same local
KoSIT/Java installation; processing does not call an external validation service.
Missing optional dependencies leave an ``unavailable`` result and retained original.

Create an inbox
---------------

An inbox belongs to one user and defines the access and deduplication boundary.
Grant the user the following Django permissions through your project's normal
permission management:

* ``django_xrechnung.add_inbox`` and ``django_xrechnung.view_inbox``;
* ``django_xrechnung.add_receiveddocument`` and
  ``django_xrechnung.view_receiveddocument``;
* ``django_xrechnung.add_validationattempt`` to retry processing, and
  ``django_xrechnung.view_validationattempt`` to query attempts directly.

.. code-block:: python

   from django_xrechnung.inbound import create_inbox, ingest_document

   inbox = create_inbox(user=user, name="Purchasing")
   with open("supplier-invoice.xml", "rb") as source:
       receipt, created = ingest_document(
           inbox.pk, source, user=user,
           filename="supplier-invoice.xml", media_type="application/xml",
       )

``user`` is your authenticated, active Django user. Ordinary users can access
only their own inboxes; ``manage_all_inboxes`` grants access to all of them,
and active superusers have it. The supplied
filename and media type are retained as metadata, not trusted as content detection.

Keep the call outside an enclosing database transaction. If your project enables
``ATOMIC_REQUESTS``, use a non-atomic view for receipt ingestion. This allows the
receipt to commit before XML inspection or validation can fail. Streams must return
bytes; read errors and oversized admission fail before creating a receipt.

Handle the result
-----------------

.. code-block:: python

   from django_xrechnung.artifacts import read_artifact

   attempt = receipt.latest_attempt
   if attempt is None:
       # A duplicate may be returned while its first processing call is running,
       # or the receiving process may have stopped after committing the receipt.
       pass
   elif attempt.validation_state == "accepted":
       report = read_artifact(attempt.report)
   else:
       findings = attempt.findings

Re-ingesting identical bytes into the same inbox returns the same receipt with
``created=False`` and does not reprocess it or replace its original metadata.
The same bytes received in another inbox produce a separate receipt.

Check ``parsing_state`` and ``reconciliation_state`` separately from validation.
``attempt.parsed`` contains asserted party, line, payment, tax and total values.
``attempt.reconciliation`` contains comparisons or an explicit reason that the
calculation was not supported. Parsed values are read-only; they do not create
outgoing invoices.
See :doc:`../reference/receipts` for supported processing and outcome meanings.

Receive a PDF with embedded XML
-------------------------------

Pass a binary PDF stream to the same ``ingest_document()`` service. When exactly
one XML candidate is present, the attempt retains it in ``extracted_xml`` and
records its hash in ``extracted_xml_sha256``. The receipt's ``original`` remains
the exact PDF. Attachment names, sizes, hashes and the selected attachment index
are available in ``attempt.evidence``.

Multiple XML candidates produce an ``unsupported`` review finding; the service
does not choose one by filename. PDFs without embedded XML and encrypted PDFs
are also retained as ``unsupported``. No OCR is performed. Acceptance describes
the embedded XML's schema/business-rule validation, not PDF/A conformance,
PDF metadata consistency, or agreement between the visible PDF and its XML.

Read originals and retry
------------------------

Always scope application reads to the current user:

.. code-block:: python

   from django_xrechnung.artifacts import read_artifact
   from django_xrechnung.models import ReceivedDocument
   from django_xrechnung.inbound import retry_document

   receipt = ReceivedDocument.objects.visible_to(user).get(pk=receipt_id)
   original_bytes = read_artifact(receipt.original)
   attempt = retry_document(receipt.pk, user=user)

Retry after correcting validator configuration or processing limits. A retry
appends evidence; it never changes the original file or earlier attempts. An inbox,
receipt, or attempt cannot be edited or deleted through the application's model
methods. Related rows and owners are protected against cascading deletion.
Your host application remains responsible for backups and retention administration.

Use the management command
--------------------------

Use the login of an existing user with the permissions listed above and an inbox
created through ``create_inbox()``:

.. code-block:: console

   python manage.py receive_document --user receiver --inbox 1 --file invoice.xml
   python manage.py receive_document --user receiver --retry 42

The command prints JSON with the receipt and attempt IDs, whether admission was
new, and the processing outcomes. Rejected or unsupported invoices are retained
and reported as outcomes; admission and permission errors fail the command.

Upload and review in the admin
------------------------------

The receiving user also needs ``is_staff=True`` for Django admin access. Open
**Received documents**, choose **Receive invoice**, select an accessible inbox,
and upload XML or PDF. Open **Review receipt** to read asserted fields,
reconciliation comparisons, unsupported XML paths and the history of attempts.
Original, report and extracted-XML downloads return stored bytes as attachments.

**View invoice**, in the receipt list and beside each attempt in the review,
lays the same asserted values out as an invoice: parties, dates, lines, the VAT
breakdown, totals and payment details. It shows the newest attempt that read any
values, or the one named by ``?attempt=<id>``. Amounts, quantities and rates
appear exactly as the sender wrote them; only codes are labelled and dates
formatted. Notices above the invoice state the validation and reconciliation
outcome, how many XML values the layout does not show, and, for a PDF, that the
values come from its embedded XML rather than its visible pages. The page prints
without the admin navigation.
**Append processing attempt** reruns processing using current configuration.

Upload and retry require CSRF-protected POST requests and run outside
``ATOMIC_REQUESTS`` for all configured database aliases. Inboxes and receipt evidence
have no admin edit/delete actions; create inboxes through the Python service.
