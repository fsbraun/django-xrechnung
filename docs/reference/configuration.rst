Configuration
=============

Settings are read at runtime from ``BASE_DIR / "pyproject.toml"`` under
``[tool.django-xrechnung]``, then overridden by the Django ``DJANGO_XRECHNUNG``
dictionary. Overrides replace top-level values; dictionaries are not deep-merged.

If the Django settings module defines no ``BASE_DIR``, the file is looked up in the
process working directory instead, so a project without ``BASE_DIR`` can pick up an
unrelated ``pyproject.toml``. Define ``BASE_DIR`` to make the location explicit.
The file is parsed once per change to its size or modification time; Django
settings are re-read on every access, so ``override_settings`` takes effect at once.

Invalid values raise ``ImproperlyConfigured``. ``manage.py check`` reports them as
``django_xrechnung.E001``–``E004`` so a mistake surfaces at startup rather than
when an invoice is finalized or a receipt admitted.

.. list-table:: Settings
   :header-rows: 1
   :widths: 25 20 55

   * - Key
     - Default
     - Meaning
   * - ``KOSIT_HOME``
     - ``""``
     - Pinned validator installation directory; required for finalization.
   * - ``KOSIT_URL``
     - ``""``
     - Base URL of a running KoSIT daemon. Empty starts a process per document.
   * - ``JAVA_BIN``
     - ``"java"``
     - Java executable name or absolute path.
   * - ``VALIDATOR_TIMEOUT``
     - ``60``
     - Time budget for each XML validation or hybrid-checking stage, in seconds.
   * - ``PAGINATION_SIZE``
     - ``20``
     - HTML list page size, clamped to 1–200.
   * - ``SELLER_DEFAULTS``
     - ``{}``
     - Seller/payment fields copied into new drafts by the helper and admin.
   * - ``INBOUND_LIMITS``
     - ``{}``
     - Overrides for the bounded receipt limits in :doc:`receipts`.
   * - ``VALIDATION_LIMITS``
     - ``{}``
     - Outbound validation limits; same keys/defaults as :doc:`receipts`, with ``seconds`` defaulting to ``VALIDATOR_TIMEOUT``.
   * - ``VERAPDF_JAR``
     - ``""``
     - Pinned veraPDF 1.30.2 CLI jar; required only for Factur-X hybrid issuance.

``KOSIT_URL`` changes only how a document reaches the validator, not which rules
apply or how a verdict is read: see :doc:`../how-to/install` for what to run and
what the daemon does not check. ``KOSIT_HOME`` stays required either way.

One configuration snapshot is used for all stages of a finalization. XML input,
reports and diagnostics are bounded; hybrid PDF size is capped by ``expanded_bytes``.
Missing tools, corrupt installations and limit violations leave the draft unissued.

Seller defaults
---------------


All keys and values must be strings. Accepted keys are:

.. code-block:: text

   supplier_name                 supplier_vat_id
   supplier_identifier           supplier_tax_id
   supplier_street               supplier_postcode
   supplier_city                 supplier_country
   supplier_contact_name         supplier_contact_phone
   supplier_contact_email        supplier_endpoint
   supplier_endpoint_scheme      payment_means_code
   payment_account               payment_account_name
   payment_terms

Unknown keys and invalid model-field values raise ``ImproperlyConfigured``.
Business constraints are checked during finalization. The equivalent TOML section
is ``[tool.django-xrechnung.SELLER_DEFAULTS]``. A Django setting for this key
replaces that entire TOML table.

Removed options
---------------

These legacy options raise ``ImproperlyConfigured``: ``XML_VALIDATION``,
``CURRENCY``, ``DEFAULT_TAX_RATE``, ``REQUIRE_TAX_ID``, ``ALLOW_NEGATIVE_AMOUNTS``,
``XML_NAMESPACE``, ``DATE_FORMAT``, ``DECIMAL_PLACES``, and
``MAX_INVOICE_NUMBER_LENGTH``. Validation is mandatory; invoice values belong on
the models.
