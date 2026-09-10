Configuration
=============

Settings are read at runtime from ``BASE_DIR / "pyproject.toml"`` under
``[tool.django-xrechnung]``, then overridden by the Django ``DJANGO_XRECHNUNG``
dictionary. Overrides replace top-level values; dictionaries are not deep-merged.

.. list-table:: Settings
   :header-rows: 1
   :widths: 25 20 55

   * - Key
     - Default
     - Meaning
   * - ``KOSIT_HOME``
     - ``""``
     - Pinned validator installation directory; required for finalization.
   * - ``JAVA_BIN``
     - ``"java"``
     - Java executable name or absolute path.
   * - ``VALIDATOR_TIMEOUT``
     - ``60``
     - Validation subprocess timeout in seconds.
   * - ``PAGINATION_SIZE``
     - ``20``
     - HTML list page size, clamped to 1–200.
   * - ``SELLER_DEFAULTS``
     - ``{}``
     - Seller/payment fields copied into new drafts by the helper and admin.
   * - ``INBOUND_LIMITS``
     - ``{}``
     - Overrides for the bounded receipt limits in :doc:`receipts`.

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
