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

For PDFs with one XML candidate, ``extracted_xml`` and ``extracted_xml_sha256``
preserve the extracted bytes on that attempt, even if inspection or validation
rejects them. ``evidence['attachments']`` lists attachment index, name, relationship,
size, SHA-256 and XML-candidate status. ``evidence['selected_attachment']`` records
the selected index. Filenames are metadata, never filesystem paths. Retry adds a
new extraction result without overwriting earlier evidence.

Original bytes and attempts are immutable through normal model saves, queryset
updates and deletions. These safeguards do not prevent a database administrator
from changing data directly; hashes are integrity metadata, not digital signatures.

Processing support
------------------

* UBL Invoice/CreditNote and CII carrying the XRechnung 3.0 profile identifier
  are passed to the configured pinned KoSIT validator. Both accepted and rejected
  reports are retained. This validates the received XML without applying the app's
  narrower outbound model restrictions.
* Well-formed XML with another syntax or profile remains ``unsupported``.
* CII Factur-X MINIMUM, BASIC WL, BASIC, EN 16931 and EXTENDED use the corresponding
  Factur-X 1.09 XSD and Schematron from pinned ``factur-x==6.8``. Bundle hashes are
  checked before use; KoSIT produces the retained report. A schema check alone is
  never labelled accepted. Other profile identifiers remain ``unsupported``.
* PDF extraction uses pinned ``pypdf==6.18.0`` inside the isolated worker. Catalog
  attachment name trees and associated files (``/AF``) are inspected. A filespec
  referenced in both is counted once; distinct attachments with duplicate names
  are counted separately. XML candidates are identified from content or an XML
  filename, including malformed XML. Exactly one candidate is required.
* Missing optional dependencies are ``unavailable``. Encrypted PDFs, PDFs without
  embedded XML, and ambiguous multiple-XML PDFs are ``unsupported`` with findings.
* Malformed XML, DTD/entity declarations and inspection-limit violations are
  ``rejected`` with findings. They are never passed to the validator.
* Validator outages, process timeouts, and processing-resource failures are
  ``unavailable`` with ``processing_state='failed'``. Other completed inspections
  use ``processing_state='completed'``.

Parsing into invoice fields and reconciling totals both remain ``not_run``.
Received documents cannot be passed to outbound ``finalize_invoice()``.

These checks validate invoice XML, not PDF/A conformance or visible-PDF/XML
consistency. Nested archives, page-level file attachments and OCR are unsupported.
Unknown syntax/profile samples remain retrievable without conversion.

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
     - Maximum PDF attachments or XML embedded-binary elements during inspection.
   * - ``expanded_bytes``
     - 20971520
     - Total extracted attachment bytes, XML bytes and estimated inline base64 expansion; selected XML is counted once.
   * - ``xml_depth``
     - 64
     - Maximum XML nesting and PDF attachment-tree depth; cycles are rejected.
   * - ``seconds``
     - 180
     - Wall-clock budget shared by inspection and validator execution.
   * - ``report_bytes``
     - 2097152
     - Validator output-file size cap and maximum retained report size.
   * - ``output_bytes``
     - 65536
     - Maximum captured bytes per subprocess stdout/stderr stream.

XML/PDF inspection runs in a separate process, disables DTD loading and entity/network
resolution, and has a 512 MiB address-space cap. Limit violations terminate
processing without deleting the receipt. PDF decompression has output limits;
unsupported attachment compression filters are rejected. Archives are not expanded.
Retries apply current settings while preserving earlier evidence.
