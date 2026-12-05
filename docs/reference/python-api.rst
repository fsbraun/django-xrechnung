Python API and stored data
==========================

Services
--------

Operations: each one complete, in its own transaction. The checks and
calculations they build on are under `Rules`_.

.. py:function:: django_xrechnung.services.create_invoice(**values)

   Deprecated since 0.5.0, removed in 0.6: use ``create_draft``. Creates and saves
   a draft from ``SELLER_DEFAULTS`` and the keyword arguments, without validating
   it, and ignores the seller profile even when ``seller`` is given. Emits
   ``DeprecationWarning``.

.. py:function:: django_xrechnung.services.create_draft(values, *, actor=None, using=None)

   Create and save a draft from a mapping of invoice field names. Relations
   (``seller``, ``series``, ``preceding_invoice``) take an instance or a primary
   key. Protected fields (status, documents, hashes, totals, timestamps) and
   unknown names raise ``ValidationError`` naming them.

   The draft starts from seller defaults: the named seller's profile, or
   ``SELLER_DEFAULTS`` when no seller is named. Explicit values win, blank strings
   included; see :doc:`../how-to/seller-defaults`.

   It creates ordinary invoices (``380``) only. An ``invoice_type`` of ``381`` or
   ``384``, or a ``preceding_invoice``, raises ``ValidationError``: use
   ``create_adjustment``, which copies the invoice being adjusted.

   Without ``actor`` this is trusted code and may set ``owner``. With ``actor``,
   it acts as that user: it requires ``policy.CREATE``, refuses references the
   user may not use (see ``policy.check_references``), and makes the user the
   owner.

.. py:function:: django_xrechnung.services.update_draft(invoice, values, *, actor=None, expected_updated_at=None)

   Change fields of a draft, given as an invoice or its primary key. The draft is
   locked first, and every check runs under that lock, so a concurrent update
   waits instead of overwriting. With ``expected_updated_at``, a draft that has
   changed since raises ``StaleDraft``, whose ``invoice`` is the current draft.
   Finalized invoices raise ``ValidationError``; protected fields are refused as in
   ``create_draft``. A draft's ``invoice_type`` and ``preceding_invoice`` are fixed
   when it is created: changing either raises ``ValidationError``.

   With ``actor``, it requires ``policy.EDIT`` and that the user can see the draft,
   checked before freshness so a stale timestamp reveals nothing about other
   users' drafts. An invisible or missing draft raises ``PermissionDenied``.
   Without ``actor``, a missing draft raises ``XRechnungInvoice.DoesNotExist``.

.. py:function:: django_xrechnung.services.replace_lines(invoice, lines, *, actor=None, expected_updated_at=None, source_type="")

   Replace all lines of a draft, with their allowances, and recalculate the
   totals, all or nothing. ``lines`` is anything ``materialize_lines`` accepts:
   ``SourceLine`` values or an object with ``get_invoice_lines()``. The draft is
   locked and checked exactly as in ``update_draft``, including
   ``expected_updated_at`` and, with ``actor``, permissions and visibility. The
   ``EDIT`` permissions are enough: lines are part of the invoice. Returns the
   draft with its new totals. An empty ``lines`` raises ``ValidationError`` and
   keeps the existing lines.

.. py:exception:: django_xrechnung.services.StaleDraft

   Raised by ``update_draft`` and ``replace_lines`` when ``expected_updated_at``
   no longer matches.

.. py:function:: django_xrechnung.services.finalize_invoice(invoice, *, actor=None)

   Lock a saved invoice, given as the invoice or its primary key, and its lines,
   validate, freeze calculated values, generate the selected XML and PDF, and store
   both with the KoSIT report. Returns the refreshed invoice. Save pending changes
   before calling. Repeated calls on a finalized invoice return its stored
   artifacts.

   Without ``actor`` this is trusted code. With ``actor``, it requires
   ``policy.FINALIZE`` and that the user can see the invoice, checked on the
   locked row before anything else, including before a finalized invoice's
   stored artifacts are returned. An invisible or missing invoice raises
   ``PermissionDenied``; without ``actor``, a missing one raises
   ``XRechnungInvoice.DoesNotExist``. The admin, the review pages and the JSON
   API all pass the user.

   Invalid invoice data or KoSIT rejection raises Django ``ValidationError``.
   Unavailable validator tooling raises ``django_xrechnung.validation.ValidatorUnavailable``;
   missing PDF rendering dependencies raise ``django_xrechnung.pdf.PDFUnavailable``.
   Failures roll back finalization.

.. py:function:: django_xrechnung.services.check_buyer_vat_id(invoice, *, actor=None)

   Check a draft's buyer VAT ID with the function named in ``VAT_ID_CHECK`` and
   store the result in ``buyer_vat_check``. Returns the stored mapping:
   ``vat_id``, ``valid``, ``checked_at``, ``service``, ``name``, ``address`` and
   ``request_identifier``. Raises ``ImproperlyConfigured`` without the setting,
   and ``ValidationError`` when there is no well-formed VAT ID, when the service
   gives no answer, or when the VAT ID changed during the call. With ``actor``,
   requires ``policy.EDIT`` on the invoice. The service is called outside any
   transaction.

   A check function takes ``(vat_id, *, requester_vat_id)`` and returns a mapping
   with at least ``valid``, optionally ``name``, ``address`` and
   ``request_identifier``. It raises
   ``django_xrechnung.vies.VatCheckUnavailable`` when it cannot answer.
   ``django_xrechnung.vies.check_vat_id`` is one, for VIES.

.. py:function:: django_xrechnung.services.create_adjustment(source, *, invoice_number, invoice_date, invoice_type, adjustment_reason, actor=None)

   Create and return a saved draft referencing a persisted finalized invoice,
   given as the invoice or its primary key. The only way to create a credit note
   or corrected invoice.
   Accepts type ``381`` (credit note) or ``384`` (corrected invoice). Copies parties,
   ownership, and lines without applying seller defaults. Clears the due date;
   credit drafts also clear payment account, account name, and terms. Invalid
   source, duplicate number, missing reason, or invalid date raises Django
   ``ValidationError`` and leaves no partial copy.

   Without ``actor`` this is trusted code. With ``actor``, it requires
   ``policy.ADJUST``, and ``source`` must be an invoice the user may adjust
   (``XRechnungInvoice.objects.adjustable_by``); otherwise, and for a source that
   does not exist, it raises ``PermissionDenied``. See :doc:`../how-to/adjustments`
   for the review and issuance workflow.

Rules
-----

``django_xrechnung.rules`` holds the calculations and checks, with no side
effects: nothing there writes to the database or asks who the caller is. Both
functions below are also importable from ``django_xrechnung.services``, where
they lived before 0.5.0, and those imports keep working.

.. py:function:: django_xrechnung.rules.calculate_totals(lines)

   Return a ``Totals`` value with Decimal ``net``, ``tax``, and ``payable`` and a
   ``breakdown`` tuple. Each group is ``(category, rate, taxable, tax)``.
   Does not save changes. See :doc:`../explanation/calculations`.

.. py:function:: django_xrechnung.rules.validate_invoice(invoice, lines)

   Check the invoice, lines, supported scope, and stored totals. Return calculated
   totals or raise Django ``ValidationError``. Does not issue the invoice.

.. py:function:: django_xrechnung.rules.invoice_warnings(invoice, lines)

   Return a list of messages about what looks wrong but does not stop issuing:
   currently a standard-rated line at a rate the seller's country did not have on
   the invoice's service date. See :doc:`../how-to/vat-categories`.

.. py:function:: django_xrechnung.vat.suggest_category(seller_country, buyer_country, *, supply, buyer_vat_id="", business=None)

   Return a ``Suggestion`` with ``category`` and ``explanation`` under the general
   EU rules, or None for a seller outside the EU. ``supply`` is ``"goods"`` or
   ``"services"``. See :ref:`suggest-a-category`.

.. py:function:: django_xrechnung.countries.vat_rates(country, on=None)

   Return ``(standard, reduced)`` as Decimals for the rates in force on ``on``
   (default: today), or None for a country without a table.

Access policy
-------------

``django_xrechnung.policy`` holds the access rules the admin, the JSON API and
the review pages share. Actions are tuples of Django permissions, each including
the view permission: ``VIEW``, ``CREATE``, ``EDIT``, ``FINALIZE`` and ``ADJUST``.
``MANAGE_ALL`` is the permission that lifts the ownership limit. Received
documents have their own permissions and are not covered.

.. py:function:: django_xrechnung.policy.allowed(user, action)

   Whether an active ``user`` holds every permission in ``action``.

.. py:function:: django_xrechnung.policy.require(user, action, invoice=None)

   Raise ``PermissionDenied`` unless ``user`` may perform ``action`` and, when
   given, can see ``invoice``, checked in the database the invoice was loaded
   from. Both failures raise the same exception, so callers do not reveal whether
   an invisible invoice exists.

.. py:function:: django_xrechnung.policy.check_references(user, values, using=None)

   Raise ``ValidationError`` for any ``seller_id``, ``series_id`` or
   ``preceding_invoice_id`` in ``values`` that ``user`` may not use, keyed by field
   name, looked up in the ``using`` database, the one the operation writes to. A
   missing id and a forbidden one get the same message.

Validation
----------

Two entry points, for two kinds of input. Both end at the same pinned validator.

.. py:function:: django_xrechnung.validation.validate_document(xml, *, settings=None)

   Validate arbitrary, possibly hostile bytes. Detects syntax and profile, bounds
   size, depth and time, and runs every step in a separate resource-limited process.
   Returns a ``ReceiptResult``: ``validation_state``, original ``report`` bytes,
   findings, parsed values, reconciliation, profile and tool evidence. Use this for
   anything you did not generate yourself. The existing ``validate_xml(xml)``
   report-or-exception API remains available and calls this function.

.. py:function:: django_xrechnung.validation.validate_generated(xml, *, syntax, profile, settings)

   Validate bytes this package just serialized, as ``finalize_invoice()`` does.
   ``syntax`` is an invoice ``xml_syntax`` value and ``profile`` the identifier the
   document must declare; nothing is re-detected, and the untrusted-input pipeline is
   skipped. A cheap in-process check confirms the document declares the selected
   syntax and profile before the validator runs. Returns a ``ValidationOutcome``
   with ``validation_state`` (``accepted`` or ``rejected``), ``report``, ``findings``,
   ``evidence`` and ``profile``. Anything that prevents a verdict — a missing or
   modified installation, a timeout, an unreadable report — raises
   ``ValidatorUnavailable`` rather than being recorded as an invoice outcome.

   Never call this on input you did not produce: it applies none of the bounds that
   make ``validate_document`` safe for untrusted documents.

.. py:function:: django_xrechnung.validation.require_accepted(result)

   Return the report text of an accepted result from either function; raise
   ``ValidationError`` for a rejected one and ``ValidatorUnavailable`` when no
   verdict was reached.

Peppol
------

See :doc:`../how-to/peppol` for how these fit together.

.. py:function:: django_xrechnung.peppol.envelope(invoice)

   Return an :py:class:`~django_xrechnung.peppol.Envelope` for an issued Peppol
   invoice. Raises ``ValueError`` for a draft, for an invoice issued in another
   format, and when the stored XML no longer matches the ``xml_sha256`` recorded at
   issue.

.. py:class:: django_xrechnung.peppol.Envelope

   What an access point needs: ``invoice_number``; ``sender`` and ``receiver`` as
   participant identifiers without their scheme (``0204:991-33333TEST-33``), and
   ``sender_id`` and ``receiver_id`` with it; ``document_type`` and ``process``
   identifiers; ``document``, the issued XML as bytes; and its ``sha256``.

.. py:class:: django_xrechnung.peppol.Transport

   The protocol a host's connection to its access point provider meets:
   ``send(envelope)`` returns the provider's transmission identifier and raises
   when the document was not taken; ``status(transmission_id)`` returns the
   provider's answer as text.

.. py:function:: django_xrechnung.peppol.get_transport(settings=None)

   Return an instance of the class ``PEPPOL_TRANSPORT`` names. Raises
   ``ImproperlyConfigured`` when the setting is empty or the class lacks
   ``send()`` or ``status()``.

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
* Electronic addresses: ``clean()`` checks each ``*_endpoint`` against its
  ``*_endpoint_scheme`` (any code of the official list, such as ``EM``,
  ``0204``, ``9930`` or ``0088``); see
  :doc:`../how-to/electronic-addresses`.
* Payment: ``currency``, ``payment_means_code``, ``payment_account``, and
  ``payment_account_name``. ``tax_currency`` (BT-6) and ``tax_exchange_rate``
  (six decimals) state the VAT in the seller's accounting currency when the
  invoice is in another one; see :doc:`../how-to/cross-border`.
* Access and lifecycle: nullable ``owner`` (user foreign key), ``status``
  (``draft`` or ``finalized``), ``created_at``, ``updated_at``, ``finalized_at``.
* Adjustment fields: nullable protected ``preceding_invoice`` (self foreign key,
  reverse relation ``adjustments``) and ``adjustment_reason`` (500 characters).
* VAT exemption: ``tax_exemption_reason`` (500 characters) and
  ``tax_exemption_code`` (a VATEX code for E lines). E lines need one of them;
  K and G may give a reason; without E, K or G lines both stay empty.
* ``buyer_vat_check``: the last result of ``check_buyer_vat_id``, read-only.
* Output: ``xml_syntax`` (``ubl``/``cii``), ``xml_profile`` (``xrechnung_3``/
  ``facturx_en16931``), and ``pdf_mode`` (``plain``/``facturx``).
* Calculated fields: ``net_amount``, ``tax_amount``, ``total_amount``.
* Stored artifacts: ``xml``, ``pdf``, ``validation_report`` and ``hybrid_report``
  are read-only ``FileField``\ s on the configured storage, plus
  ``validator_version``. New issuance also stores ``xml_sha256``, ``pdf_sha256``,
  ``report_sha256``, and an ``evidence`` manifest. ``evidence["hybrid"]`` holds the
  embedded invoice's ``attachment_sha256`` and ``pdfa_check``, which names the check
  that applied. ``hybrid_report`` and its hash exist only when that was veraPDF.

Read a stored artifact with ``django_xrechnung.artifacts.read_artifact``, which
reopens the file so repeated reads work:

.. code-block:: python

   from django_xrechnung.artifacts import read_artifact

   xml = read_artifact(invoice.xml).decode("utf-8")
   pdf = read_artifact(invoice.pdf)

``invoice.xml_content`` (text) and ``invoice.pdf_content`` (bytes) remain as
read-only properties over the same files. Where the files are written is set by
``ARTIFACTS``; see :doc:`configuration`. Amounts and artifacts are managed by the
app. Drafts can be incomplete; finalization enforces :doc:`supported-invoices`.

``django_xrechnung.retention`` removes stored documents when their retention period
ends: ``retire(instance)`` deletes the files and clears the paths but keeps the row
and its hashes, and ``delete_record(instance)`` removes the row as well. They are
the only supported way to do either; see :doc:`../how-to/retention`.

Line model
----------

``django_xrechnung.models.XRechnungLineItem`` has an ``invoice`` foreign key
(reverse relation ``line_items``), unique per-invoice positive ``position``,
``description`` (500 characters), ``quantity`` (three decimals), ``unit_code``
(any UN/ECE Recommendation 20 or 21 code, checked on save; default ``C62``),
``unit_price`` (six decimals), ``tax_category`` (S, Z, E, AE, K, G, O — see
:doc:`../how-to/vat-categories`), ``tax_rate`` (two decimals), and
calculated ``line_total`` (two decimals).

Saving or deleting a line updates parent totals. Call ``invoice.refresh_from_db()``
to see these changes on an existing instance. Existing lines cannot be reassigned
to another invoice. Finalized invoices and lines reject edits and deletion.
Bulk create/update operations are disabled; direct SQL and private managers are
outside these API safeguards.

Seller models
-------------

``django_xrechnung.models.SellerProfile`` is a legal entity this installation
issues invoices for: an internal ``name`` (unique, never exported), ``is_active``,
and the seller and payment fields a draft inherits. ``draft_defaults()`` returns
them as a plain dict. ``SellerProfile.objects.visible_to(user)`` scopes profiles to
the user's memberships, or all of them with ``manage_all_invoices``.

``django_xrechnung.models.SellerMembership`` links a user to a seller, unique per
pair. Membership is additional to ownership: a user sees an invoice if they own
it, belong to its seller, or hold ``manage_all_invoices``. It decides *which*
invoices, not what the user may do with them — the usual permissions still apply.

``XRechnungInvoice.seller`` and ``Inbox.seller`` are optional links, protected
against deleting a seller that still has records. The invoice never reads seller
values back through this link; they are copied onto the draft when it is created,
so editing a profile cannot change an already-issued document.

``django_xrechnung.sellers`` maps existing records, which ordinary saves cannot do
because finalized invoices refuse edits. ``assign_seller(invoice, seller)`` sets
the link on one invoice, finalized or not, without touching stored bytes, hashes,
evidence or ``finalized_at``, and refuses an inactive seller.
``assign_seller_to_unmapped(seller, queryset=None)`` claims every invoice that has
no seller yet and returns how many. See :doc:`../how-to/multiple-sellers`.

Cash discount model
-------------------

``django_xrechnung.models.XRechnungCashDiscount`` has an ``invoice`` foreign key
(reverse relation ``cash_discounts``), ``days`` (at least 1, unique per invoice),
``percentage`` (0.01 to 99.99) and an optional ``base_amount``. Saving one never
changes the invoice totals, and finalized invoices reject edits and deletion. The
issued payment terms carry each row as a BR-DE-18 line; see
:doc:`../how-to/cash-discounts`.

Line allowance and charge model
-------------------------------

``django_xrechnung.models.XRechnungLineAllowanceCharge`` has a ``line`` foreign key
(reverse relation ``allowance_charges``), ``is_charge`` (false for an allowance,
BG-27; true for a charge, BG-28), positive ``amount`` (BT-136/BT-141), optional
``base_amount`` (BT-137/BT-142) and ``percentage`` (BT-138/BT-143), and ``reason``
(BT-139/BT-144) with ``reason_code`` (BT-140/BT-145).

At least one of ``reason`` and ``reason_code`` is required. A ``percentage``
requires a ``base_amount``, and when both are given ``amount`` must equal their
product rounded to the cent.

Saving or deleting one recalculates the line's ``line_total`` and the invoice
totals, so ``line.refresh_from_db()`` and ``invoice.refresh_from_db()`` are needed
to see the change on instances already in hand. They cannot be moved to another
line, and finalized invoices reject edits and deletion. A line's net amount may
not fall below zero; finalization refuses an invoice where it does.

See :doc:`../how-to/allowances`.

For separate, immutable inbound documents, see :doc:`receipts` and
:doc:`../how-to/receive-documents`. They do not use the outbound invoice models.
