Python API and stored data
==========================

Services
--------

.. py:function:: django_xrechnung.services.create_invoice(**values)

   Create and save a draft, copying configured seller defaults first. Explicit
   keyword arguments override defaults, including blank strings. Returns an
   ``XRechnungInvoice``. Does not enforce caller permissions or finalize the invoice.

.. py:function:: django_xrechnung.services.finalize_invoice(invoice)

   Reload a saved invoice and its lines under a transaction lock, validate,
   freeze calculated values, generate the selected XML and PDF, and store both with the KoSIT report. Returns the refreshed
   invoice. Save pending changes before calling. Repeated calls on a finalized
   invoice return its stored artifacts. Caller authorization is the integration's
   responsibility.

   Invalid invoice data or KoSIT rejection raises Django ``ValidationError``.
   Unavailable validator tooling raises ``django_xrechnung.validation.ValidatorUnavailable``;
   missing PDF rendering dependencies raise ``django_xrechnung.pdf.PDFUnavailable``.
   Failures roll back finalization.

.. py:function:: django_xrechnung.services.calculate_totals(lines)

   Return a ``Totals`` value with Decimal ``net``, ``tax``, and ``payable`` and a
   ``breakdown`` tuple. Each group is ``(category, rate, taxable, tax)``.
   Does not save changes. See :doc:`../explanation/calculations`.

.. py:function:: django_xrechnung.services.validate_invoice(invoice, lines)

   Check the invoice, lines, supported scope, and stored totals. Return calculated
   totals or raise Django ``ValidationError``. Does not issue the invoice.

.. py:function:: django_xrechnung.services.create_adjustment(source, *, invoice_number, invoice_date, invoice_type, adjustment_reason)

   Create and return a saved draft referencing a persisted finalized invoice.
   Accepts type ``381`` (credit note) or ``384`` (corrected invoice). Copies parties,
   ownership, and lines without applying seller defaults. Clears the due date;
   credit drafts also clear payment account, account name, and terms. Invalid
   source, duplicate number, missing reason, or invalid date raises Django
   ``ValidationError`` and leaves no partial copy. Callers enforce authorization.
   See :doc:`../how-to/adjustments` for the review and issuance workflow.

.. py:function:: django_xrechnung.validation.validate_document(xml, *, settings=None)

   Return the structured bounded validation result, including ``validation_state``,
   original ``report`` bytes, findings, profile and tool evidence. Supports the same
   pinned routes as receipt validation. ``require_accepted(result)`` returns report
   text or raises ``ValidationError`` / ``ValidatorUnavailable``. The existing
   ``validate_xml(xml)`` report-or-exception API remains available.

Invoice model
-------------

``django_xrechnung.models.XRechnungInvoice`` stores:

* Identity: unique ``invoice_number``, ``invoice_date``, ``service_date``, optional
  ``due_date``, ``payment_terms``, ``invoice_type``, and ``buyer_reference``.
* Seller: ``supplier_name``, ``supplier_vat_id``, ``supplier_tax_id``,
  ``supplier_identifier``, ``supplier_street``, ``supplier_postcode``,
  ``supplier_city``, ``supplier_country``, ``supplier_contact_name``,
  ``supplier_contact_phone``, ``supplier_contact_email``, ``supplier_endpoint``,
  and ``supplier_endpoint_scheme``.
* Buyer: ``buyer_name``, ``buyer_vat_id``, legacy ``buyer_tax_id``, ``buyer_street``,
  ``buyer_postcode``, ``buyer_city``, ``buyer_country``, ``buyer_endpoint``, and
  ``buyer_endpoint_scheme``.
* Payment: ``currency``, ``payment_means_code``, ``payment_account``, and
  ``payment_account_name``.
* Access and lifecycle: nullable ``owner`` (user foreign key), ``status``
  (``draft`` or ``finalized``), ``created_at``, ``updated_at``, ``finalized_at``.
* Adjustment fields: nullable protected ``preceding_invoice`` (self foreign key,
  reverse relation ``adjustments``) and ``adjustment_reason`` (500 characters).
* VAT exemption: ``tax_exemption_reason`` (500 characters), required when E lines
  are present, and empty otherwise at finalization.
* Output: ``xml_syntax`` (``ubl``/``cii``), ``xml_profile`` (``xrechnung_3``/
  ``facturx_en16931``), and ``pdf_mode`` (``plain``/``facturx``).
* Calculated fields: ``net_amount``, ``tax_amount``, ``total_amount``.
* Stored artifacts: ``xml_content`` (text), ``pdf_content`` (binary),
  ``validation_report`` (text), and ``validator_version``. New issuance also stores
  ``xml_sha256``, ``pdf_sha256``, ``report_sha256``, and an ``evidence`` manifest.
  Hybrid issuance additionally retains ``hybrid_report`` and
  ``embedded_validation_report`` (text); their hashes are in ``evidence["hybrid"]``.

Use ``bytes(invoice.pdf_content)`` to obtain portable PDF bytes. Amounts and
artifacts are managed by the app. Drafts can be incomplete; finalization enforces
:doc:`supported-invoices`.

Line model
----------

``django_xrechnung.models.XRechnungLineItem`` has an ``invoice`` foreign key
(reverse relation ``line_items``), unique per-invoice positive ``position``,
``description`` (500 characters), ``quantity`` (three decimals), ``unit_code``,
``unit_price`` (six decimals), ``tax_category`` (S, E, AE), ``tax_rate`` (two decimals), and
calculated ``line_total`` (two decimals).

Saving or deleting a line updates parent totals. Call ``invoice.refresh_from_db()``
to see these changes on an existing instance. Existing lines cannot be reassigned
to another invoice. Finalized invoices and lines reject edits and deletion.
Bulk create/update operations are disabled; direct SQL and private managers are
outside these API safeguards.

For separate, immutable inbound documents, see :doc:`receipts` and
:doc:`../how-to/receive-documents`. They do not use the outbound invoice models.
