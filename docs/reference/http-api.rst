HTTP endpoints
==============

The table assumes ``path("xrechnung/", include("django_xrechnung.urls"))``.
URL names use the ``django_xrechnung`` namespace.

.. list-table:: Routes under /xrechnung/
   :header-rows: 1

   * - Method
     - Path
     - URL name / result
   * - GET
     - (empty)
     - ``invoice_list`` — HTML list
   * - GET
     - ``invoice/<pk>/``
     - ``invoice_detail`` — review page
   * - POST
     - ``invoice/<pk>/finalize/``
     - ``invoice_finalize`` — finalize and redirect
   * - GET
     - ``api/invoices/``
     - ``api_invoice_list`` — JSON list
   * - GET
     - ``api/invoices/<pk>/``
     - ``api_invoice_detail`` — JSON detail
   * - GET
     - ``api/invoices/<pk>/xml/``
     - ``api_invoice_xml`` — stored XML
   * - GET
     - ``api/invoices/<pk>/pdf/``
     - ``api_invoice_pdf`` — stored PDF

HTML lists accept ``supplier``, ``start_date``, ``end_date`` (ISO dates), and
``page`` query parameters. Invalid dates produce an empty result. The JSON list
accepts ``supplier``, ``page`` and ``page_size``, and is paginated at
``PAGINATION_SIZE`` (clamped to 1–200); alongside ``invoices`` it returns
``count``, ``page``, ``pages`` and ``page_size``, and a page beyond the last is a
404. JSON detail includes ``line_items`` and ``vat_breakdown``; each VAT group has
``category``, ``rate``, ``taxable_amount``, and ``tax_amount``. Decimal values are
strings.

JSON list and detail also include ``invoice_type``, ``adjustment_reason``, and
``preceding_invoice``. The reference is null for ordinary invoices or an object
with ``id``, ``invoice_number``, and ISO ``invoice_date`` for adjustments.

JSON list and detail include ``xml_syntax``, ``xml_profile``, ``pdf_mode``,
``xml_sha256`` and ``pdf_sha256``. Downloads return the selected stored format;
a hybrid PDF contains the same CII bytes as its XML download.

E groups additionally include ``exemption_reason``. AE groups include
``exemption_reason`` and ``exemption_reason_code`` (``VATEX-EU-AE``). S groups
have no exemption fields. E and AE rates and tax amounts are zero.

All routes require invoice view permission and ownership, or permission to manage
all invoices. Finalization additionally requires change and finalize permissions
and a valid CSRF-protected POST. There is no JSON creation/editing endpoint.

.. list-table:: Notable responses
   :header-rows: 1

   * - Status
     - Meaning
   * - 302
     - HTML login redirect, or successful finalization redirect.
   * - 401
     - Anonymous API request.
   * - 403
     - Missing model permission, or failed CSRF check.
   * - 404
     - Unknown or inaccessible invoice.
   * - 409
     - Document requested for a draft.
   * - 410
     - The document was retired, or is no longer in storage. See
       :doc:`../how-to/retention`.
   * - 422
     - Finalization rejected invoice data or business rules.
   * - 503
     - Validator or PDF rendering unavailable during finalization.

GET requests never finalize invoices. Downloads stream stored artifacts from the
configured storage rather than buffering them in the response.
