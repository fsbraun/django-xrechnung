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

Scenario repository
~~~~~~~~~~~~~~~~~~~

The installation is verified against its manifest once per process and reused until
manifest.json changes, because hashing every file costs about as much as reading the
installation. A file replaced in place without touching the manifest is noticed when
the process restarts; the check catches a wrong, partial or corrupted installation,
and anything able to rewrite files inside it can rewrite the manifest too.

KoSIT refuses resources outside the repository it is given (``-r``), so the Factur-X
routes need one built from the verified rule sets. It is prepared once per process
and reused, rather than copied for every validation, and the installation itself is
never modified: its files are hard-linked into the repository and ``scenarios.xml``
is written separately.

Each route is validated with the smallest configuration that serves it, because
KoSIT compiles every scenario's Schematron when it starts. The XRechnung route keeps
only the scenarios ``route()`` can select — UBL Invoice, UBL CreditNote and CII — and
drops the installation's Extension, CVD and generic EN 16931 scenarios, which no
document reaching the validator can match. Each Factur-X profile gets a
single-scenario configuration.
``django_xrechnung.inbound_profiles.merged_scenarios(home)`` additionally returns one
configuration covering every route, for a single long-lived validator instance that
pays the compilation cost once; loading it costs roughly 2.5 seconds more than a
single-route configuration.

The generated Factur-X EN 16931 scenario matches the same profile identifier as the
stock generic ``EN16931 (CII)`` scenario. Because KoSIT requires a unique match and
reports that no scenario applied when two of them match, the merged configuration
drops the superseded stock scenario rather than relying on ordering.

``evidence['repository']`` records which configuration validated a document —
``prepared`` for a per-route one, ``merged`` for the all-routes one — alongside its
``scenario_sha256``. ``evidence['transport']`` records how the document reached the
validator: ``cli`` additionally records ``returncode`` and ``diagnostics``, while
``daemon`` records the ``status`` returned and the ``daemon`` version reported by
``/server/health``. The verdict is read from the returned report either way.
A daemon was started with its own configuration, which the application cannot
inspect, so ``evidence['scenarios']`` is ``daemon`` and no scenario digest is
recorded: the attested rules are the ones the operator started it with.

Parsed snapshots and reconciliation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Migration 0007 adds ``parsed`` and ``reconciliation`` JSON snapshots to each
immutable attempt. Earlier attempts keep empty snapshots and their original states;
retry explicitly to obtain parsed values. Neither snapshot is an outbound model.

``parsed['version'] == 1`` identifies the value shape. It includes document
identifiers, supplier/buyer dictionaries, payment details, ``lines``, ``taxes``
and ``amounts``. Numeric values and dates remain strings exactly as asserted
(including CII date formats); absent values are ``None``. CII uses the pinned
``drafthorse==2025.2.0`` reader from the ``inbound`` extra, with a projection of the
original XML that retains lexical values. No received invoice is reserialized.
``unmodeled`` lists unconsumed XML values/attributes and their original paths;
the original XML remains authoritative. Repeated singleton fields make parsing
``rejected`` rather than silently selecting a unique value.

Reconciliation uses Decimal arithmetic with cent rounding, ``ROUND_HALF_UP``.
It supports EUR document types 380/381/384, unit prices with absent or unit base
quantities, and VAT groups S at 7%/19% or E/AE at 0%. It compares each line net
with quantity times price, tax bases with grouped line nets, group VAT with the
rounded base times rate, and document net/tax/gross/due totals with their sums.
Credit notes retain their asserted signs. Results contain ``checks`` with
``field``, ``asserted``, ``expected`` and ``matches``; any mismatch is ``rejected``.

``unsupported`` includes a ``reason`` when calculations cannot be completed:
nonzero allowances, charges, prepayments or rounding; allowance/charge elements;
unknown calculation fields; other currencies/rates; ambiguous values; or missing
line/tax detail (for example MINIMUM and BASIC WL). Partial checks never imply
acceptance. Numbers must be finite, at most 50 characters, within ±10^18, with
at most 12 decimal places. These calculation limits do not reject admission.

Parsing, reconciliation and KoSIT validation are independent outcomes. A failed
validator does not erase a parsed snapshot. An accepted reconciliation is a
comparison of the supported arithmetic, not schema, tax-treatment or legal approval.
Received documents cannot be passed to outbound ``finalize_invoice()``.

The admin's invoice view (``admin:xrechnung_invoice``) is a presentation of one
attempt's ``parsed`` snapshot built by
``django_xrechnung.inbound_display.invoice_display(parsed)``. It adds labels for
document type, VAT category, unit, payment means and tax-identifier scheme codes,
and turns ISO and ``YYYYMMDD`` dates into dates; unrecognised codes and dates are
shown as received. It calculates nothing, reads no XML and is not a legally
binding rendering: the original file remains authoritative.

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
     - Wall-clock budget shared by inspection, parsing and validator execution.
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
Parsed JSON has a file-size cap of the larger of ``report_bytes`` and
``expanded_bytes``; it is not sent through the diagnostic output stream.
Retries apply current settings while preserving earlier evidence.

Normalized value keys
---------------------

The shared dictionaries used by UBL and CII snapshots have these keys:

* ``supplier`` / ``buyer``: ``name``, ``identifier``, ``street``, ``city``,
  ``postcode``, ``country``, ``endpoint``, ``endpoint_scheme``, ``contact_name``,
  ``contact_phone``, ``contact_email`` and ``tax_identifiers`` (a list of asserted
  ``value`` / ``scheme`` pairs).
* Each ``lines`` entry: ``id``, ``name``, ``quantity``, ``unit``, ``price``,
  ``base_quantity``, ``net``, ``category``, ``rate`` and ``tax_scheme``.
* Each ``taxes`` entry: ``net``, ``tax``, ``category``, ``rate``, ``tax_scheme``,
  ``exemption_reason`` and ``exemption_reason_code``.
* ``amounts``: ``line_net``, ``net``, ``tax``, ``gross``, ``due``, ``prepaid``,
  ``rounding``, ``allowance`` and ``charge``.
* ``payment``: ``means``, ``reference``, ``account``, ``account_name``, ``terms``
  and ``due_date``. UBL invoices can also assert ``due_date`` at document level.

Read ``unmodeled`` for other fields, including richer addresses, alternative
identifiers and delivery details. The parser does not choose among ambiguous
singleton values or turn missing data into zero. ``unsupported_calculation_fields``
lists paths that prevent complete reconciliation.
