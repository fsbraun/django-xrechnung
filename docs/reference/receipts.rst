Inbound receipt reference
============================

Python services
---------------

``django_xrechnung.inbound.create_inbox(*, user, name)`` returns an owned
``Inbox``. ``ingest_document(inbox_id, source, *, user, filename='', media_type='')``
returns ``(ReceivedDocument, created)``. ``source`` is bytes or a binary stream.
``retry_document(document_id, *, user)`` returns a new ``ValidationAttempt``.

Ingestion and retry require autocommit outside any outer transaction. Permission
failures raise ``PermissionDenied``. Invalid admission metadata and oversized
files raise ``ValidationError`` before storage. Invalid limit settings raise
``ImproperlyConfigured``. Admitted processing errors are recorded on an attempt.
A database or process failure can leave a receipt with no attempt; explicitly
retry it after recovery. No background worker is started automatically.

Stored evidence
---------------

``Inbox`` stores its owner, name and creation time. ``ReceivedDocument`` stores
the inbox, exact original bytes, SHA-256, byte size, supplied filename/media type,
and receipt time. A database constraint makes ``(inbox, sha256)`` unique.

``ValidationAttempt`` stores processing, validation, parsing and reconciliation
states separately, detected syntax/profile/media type, findings, raw report bytes
and their SHA-256, timestamps, configured limits, and available validator/rule
identifiers, manifest hash, execution status and duration. ``latest_attempt`` on a
receipt returns its newest attempt, or ``None`` before an attempt has been stored.

Original bytes and attempts are immutable through normal model saves, queryset
updates and deletions. These safeguards do not prevent a database administrator
from changing data directly; hashes are integrity metadata, not digital signatures.

Processing support
------------------

* UBL Invoice and CreditNote carrying the XRechnung 3.0 customization identifier
  are passed to the configured pinned KoSIT validator. Both accepted and rejected
  reports are retained. This validates the received XML without applying the app's
  narrower outbound model restrictions.
* Well-formed XML with another syntax or profile remains ``unsupported``.
* PDF originals are retained as ``unsupported``; no attachments are extracted yet.
* Malformed XML, DTD/entity declarations and inspection-limit violations are
  ``rejected`` with findings. They are never passed to the validator.
* Validator outages, process timeouts, and processing-resource failures are
  ``unavailable`` with ``processing_state='failed'``. Other completed inspections
  use ``processing_state='completed'``.

Parsing into invoice fields and reconciling totals both remain ``not_run``.
Received documents cannot be passed to outbound ``finalize_invoice()``.

Limits
------

Configure ``DJANGO_XRECHNUNG['INBOUND_LIMITS']`` with any of these positive integer
values; omitted keys retain their defaults. Unknown keys are rejected. The entire
configuration is captured once per processing attempt.

.. list-table:: Inbound limits
   :header-rows: 1

   * - Key
     - Default
     - Meaning
   * - ``input_bytes``
     - 10485760
     - Maximum admission size; reads stop at the limit plus one byte.
   * - ``attachments``
     - 16
     - Maximum XML embedded-binary elements during inspection; no extraction yet.
   * - ``expanded_bytes``
     - 20971520
     - XML bytes plus a conservative embedded-base64 decoded-size estimate.
   * - ``xml_depth``
     - 64
     - Maximum XML element nesting.
   * - ``seconds``
     - 180
     - Wall-clock budget shared by inspection and validator execution.
   * - ``report_bytes``
     - 2097152
     - Validator output-file size cap and maximum retained report size.
   * - ``output_bytes``
     - 65536
     - Maximum captured bytes per subprocess stdout/stderr stream.

XML inspection runs in a separate process, disables DTD loading and entity/network
resolution, and has a 512 MiB address-space cap. Limit violations terminate
processing without deleting the receipt. PDF/archive expansion is not performed.
Retries apply current settings while preserving earlier evidence.
