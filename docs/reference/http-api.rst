HTTP endpoints
==============

The table assumes ``path("xrechnung/", include("django_xrechnung.urls"))``.
URL names use the ``django_xrechnung`` namespace.

The write endpoints below were added in **0.3.0**. Version 0.2.0 supports JSON
reads and the HTML finalization action.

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
   * - POST
     - ``api/invoices/create/``
     - ``api_invoice_create`` — create a draft
   * - PATCH
     - ``api/invoices/<pk>/update/``
     - ``api_invoice_update`` — update draft fields
   * - PUT
     - ``api/invoices/<pk>/lines/``
     - ``api_invoice_lines`` — replace all draft lines
   * - POST
     - ``api/invoices/<pk>/adjust/``
     - ``api_invoice_adjust`` — create a credit note or corrected invoice
   * - POST
     - ``api/invoices/<pk>/check-vat-id/``
     - ``api_invoice_check_vat_id`` — check the buyer VAT ID (opt-in)
   * - POST
     - ``api/invoices/<pk>/finalize/``
     - ``api_invoice_finalize`` — finalize and return JSON

Reading invoices
------------------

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

E groups additionally include ``exemption_reason``, and ``exemption_reason_code``
when the invoice has a ``tax_exemption_code``. AE, K, G and O groups include
``exemption_reason`` and ``exemption_reason_code``. S and Z groups have no
exemption fields. Rates and tax amounts are zero for every category except S;
see :doc:`../how-to/vat-categories` for the rules and codes.

JSON detail also includes ``tax_exemption_code``, ``tax_currency``,
``tax_exchange_rate`` (a string or null), ``buyer_vat_check`` (the last check, or
null), ``warnings`` (messages that do not block issuing, such as an unusual VAT
rate; empty once issued) and ``suggested_tax_category``, an object with the
category the EU rules suggest for ``goods`` and for ``services``, or null.

Authentication and permissions
--------------------------------

All routes require an authenticated user with
``django_xrechnung.view_xrechnunginvoice``. Access to existing invoices is limited
to their owner, members of their seller, or users with
``django_xrechnung.manage_all_invoices``. Ordinary model permissions still apply.

Creation additionally requires ``add_xrechnunginvoice``; editing fields or
replacing lines requires ``change_xrechnunginvoice``. Both finalization routes
require ``change_xrechnunginvoice`` and ``finalize_xrechnunginvoice``. These
permission codenames also use the ``django_xrechnung`` app label.

Writes use Django session authentication and CSRF protection. Send the session
cookie and a valid CSRF token (for example, the ``X-CSRFToken`` header), with
``Content-Type: application/json`` for JSON bodies. The package does not supply
token authentication. CSRF and method rejection responses may be HTML rather
than JSON.

Creating and updating drafts
------------------------------

POST a JSON object of invoice fields to ``api/invoices/create/``. The new draft
belongs to the authenticated user. It starts from seller defaults, as everywhere:
the named ``seller``'s profile, or ``SELLER_DEFAULTS`` without one; fields you
send, including empty strings, win (see :doc:`../how-to/seller-defaults`). A
successful creation returns ``201`` and an invoice object containing its ``id``
and ``updated_at`` timestamp. This endpoint creates ordinary invoices only:
``invoice_type`` other than ``380``, or any ``preceding_invoice``, returns
``400`` pointing to the adjust endpoint below.

PATCH ``api/invoices/<pk>/update/`` with only the fields to change. A successful
update returns ``200`` and the invoice object. A draft's ``invoice_type`` and
``preceding_invoice`` cannot be changed; sending their current values is
accepted. Relations ``seller`` and ``series`` accept primary-key values, not
nested objects. They must be ones the user may use, the same ones the admin
offers: a seller the user belongs to that is still active, and a number series
of such a seller or the legacy series. Anything else, including an id that does
not exist, returns ``400`` with the same message for that field. Dates use ISO ``YYYY-MM-DD`` strings; send decimal values as
strings.

Accepted invoice fields are:

* Identity: ``seller``, ``series``, ``invoice_number``, ``invoice_date``,
  ``service_date``, ``due_date``, ``invoice_type``, ``preceding_invoice``,
  ``adjustment_reason``, ``tax_exemption_reason``, ``tax_exemption_code`` and
  ``output_format``.
* References: ``buyer_reference``, ``order_reference``, ``sales_order_reference``,
  ``contract_reference``, ``project_reference``, ``despatch_advice_reference``,
  ``receiving_advice_reference`` and ``tender_reference``.
* Delivery: ``delivery_name``, ``delivery_location_id``, ``delivery_street``,
  ``delivery_postcode``, ``delivery_city`` and ``delivery_country``.
* Supplier: ``supplier_name``, ``supplier_tax_id``, ``supplier_vat_id``,
  ``supplier_identifier``, ``supplier_street``, ``supplier_city``,
  ``supplier_postcode``, ``supplier_country``, ``supplier_contact_name``,
  ``supplier_contact_phone``, ``supplier_contact_email``, ``supplier_endpoint``
  and ``supplier_endpoint_scheme``.
* Buyer: ``buyer_name``, ``buyer_tax_id``, ``buyer_vat_id``, ``buyer_street``,
  ``buyer_city``, ``buyer_postcode``, ``buyer_country``, ``buyer_endpoint`` and
  ``buyer_endpoint_scheme``.
* Payment: ``payment_terms``, ``payment_means_code``, ``payment_account``,
  ``payment_account_name``, ``mandate_reference``, ``creditor_identifier``,
  ``debited_account``, ``card_account_number``, ``card_holder_name``, ``currency``,
  ``tax_currency``, ``tax_exchange_rate``, ``prepaid_amount`` and
  ``rounding_amount``.

Unknown invoice fields and calculated or issuance fields, including totals,
status, artifacts, hashes and evidence, are rejected with ``400``. The current
write API does not accept ``document_locale``, nested attachments, instalments,
cash discounts or allowances. Use the admin or Python services for those. Finalized invoices
cannot be edited.

For creation retries, send an ``Idempotency-Key`` header of at most 200
characters. Once a creation has succeeded, reusing its key as the same user
returns the associated invoice with ``200``. This returns the invoice's current
representation; it does not compare the new body with the original request.
Use a new key for each intended new invoice. The key is claimed in the same
transaction that creates the invoice, so two requests with one key arriving at
the same time also create a single invoice: the second waits for the first and
then receives its result. A request that fails leaves the key unused. A replay
returns the invoice only while the user may still see it, and ``404``
otherwise. Creation and adjustment use this header; other write endpoints do
not.

On PATCH and line replacement, optionally include ``expected_updated_at`` with
the exact timestamp from a previous write response. A different timestamp
returns ``409`` and the current ``updated_at`` instead of applying the edit.
Omitting it skips this check. The GET list and detail responses do not currently
include this timestamp. For example, a PATCH body can be:

.. code-block:: json

   {
     "buyer_reference": "04011000-12345-03",
     "expected_updated_at": "2026-10-02T10:15:30.123456+00:00"
   }

Credit notes and corrected invoices
-----------------------------------

POST to ``api/invoices/<pk>/adjust/``, where ``pk`` is the finalized invoice or
corrected invoice to adjust, with exactly these fields:

.. code-block:: json

   {
     "invoice_number": "CN-2026-001",
     "invoice_date": "2026-09-10",
     "invoice_type": "381",
     "adjustment_reason": "Returned items"
   }

``invoice_type`` is ``381`` for a credit note or ``384`` for a corrected invoice.
The new draft copies the invoice's parties and lines, as in
:doc:`../how-to/adjustments`; a credit note starts without payment details.
Review it with ``update/`` and ``lines/``, then finalize. A successful request
returns ``201`` and the draft. It needs the invoice view, add and change
permissions. An invoice the user may not adjust, a draft, and one that does not
exist all return ``404``. ``Idempotency-Key`` works as for creation.

Replacing lines and finalizing
--------------------------------

PUT a nonempty ``lines`` array to ``api/invoices/<pk>/lines/``. All existing
lines and their allowances are replaced in one transaction; a failed replacement
leaves the existing lines intact. Each line requires ``description`` and
``unit_price``. Optional fields are ``quantity`` (default ``1``), ``unit_code``
(``C62``), ``tax_category`` (``S``), ``tax_rate`` (the standard rate of the
seller's country for S, else ``0``), ``supply`` (``goods`` or ``services``; with
an empty ``tax_category``, the category is suggested from the parties' countries,
see :doc:`../how-to/line-sources`), ``source_id`` and ``source_version``. Array order sets positions starting at 1; any supplied
``position`` is ignored. Provenance is stored with ``source_type="api"``.

.. code-block:: json

   {
     "lines": [
       {
         "description": "Consulting",
         "quantity": "2",
         "unit_code": "HUR",
         "unit_price": "50.00",
         "tax_category": "S",
         "tax_rate": "19"
       }
     ]
   }

Checking the buyer VAT ID
-------------------------

POST to ``api/invoices/<pk>/check-vat-id/`` to check the draft's buyer VAT ID
with the service configured in ``VAT_ID_CHECK``; no request body is required. It
needs the invoice change permission and returns ``200`` with the stored result,
``400`` when there is no VAT ID or the service gave no answer, and ``501`` when no
check is configured. See :doc:`../how-to/cross-border`.

POST to ``api/invoices/<pk>/finalize/`` to issue the invoice; no request body is
required. This runs the same finalization service as the admin and returns
``200`` with the invoice object. Repeating a successful finalization returns the
already-issued invoice without regenerating its documents. Download the stored
artifacts through the XML and PDF endpoints.

Responses
-----------

.. list-table:: Notable responses
   :header-rows: 1

   * - Status
     - Meaning
   * - 200
     - Successful JSON read, update, line replacement, finalization or creation replay.
   * - 201
     - Draft created.
   * - 302
     - HTML login redirect, or successful finalization redirect.
   * - 400
     - JSON write rejected: invalid input, unknown fields, an edit to a finalized
       invoice, or invoice validation failure. The JSON body contains ``error``
       and validation ``detail``.
   * - 401
     - Anonymous API request.
   * - 403
     - Missing model permission, or failed CSRF check.
   * - 404
     - Unknown or inaccessible invoice.
   * - 405
     - Unsupported HTTP method.
   * - 409
     - Document requested for a draft, or ``expected_updated_at`` is stale.
   * - 410
     - The document was retired, or is no longer in storage. See
       :doc:`../how-to/retention`.
   * - 422
     - HTML finalization rejected invoice data or business rules. The JSON write
       endpoint reports validation errors as ``400``.
   * - 503
     - Validator or PDF rendering unavailable during finalization.

GET requests never finalize invoices. Downloads stream stored artifacts from the
configured storage rather than buffering them in the response.
