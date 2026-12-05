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
``django_xrechnung.E001``–``E004`` and ``E008``–``E011`` so a mistake surfaces at startup
rather than when an invoice is finalized or a receipt admitted.

.. list-table:: Settings
   :header-rows: 1
   :widths: 25 20 55

   * - Key
     - Default
     - Meaning
   * - ``KOSIT_HOME``
     - ``""``
     - Pinned validator installation directory; required for finalization. It
       may hold the rules alone, for the Java-free backend.
   * - ``VALIDATOR_BACKEND``
     - ``"auto"``
     - What runs the pinned rules: ``"kosit"`` (Java), ``"python"`` (no Java,
       needs the ``validator`` extra) or ``"auto"``. See
       :ref:`validate-without-java`.
   * - ``KOSIT_URL``
     - ``""``
     - Base URL of a running KoSIT daemon. Empty starts a process per document.
       Used by the ``kosit`` backend only.
   * - ``JAVA_BIN``
     - ``"java"``
     - Java executable name or absolute path, for KoSIT and veraPDF. Unused when
       neither runs.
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
   * - ``PDFA_CHECK``
     - ``"auto"``
     - What judges a Factur-X hybrid's PDF/A-3b conformance: ``"structural"`` (no
       Java), ``"verapdf"`` (every PDF, needs ``VERAPDF_JAR`` and Java) or
       ``"auto"``, which uses veraPDF where ``VERAPDF_JAR`` is set. See
       :ref:`pdfa-check`.
   * - ``VERAPDF_JAR``
     - ``""``
     - Pinned veraPDF 1.30.2 CLI jar. Optional; setting it turns on the veraPDF
       check for Factur-X hybrid issuance.
   * - ``ARTIFACTS``
     - ``{}``
     - Where issued documents and received originals are written; see below.
   * - ``SIGNING``
     - ``{}``
     - ``BACKEND`` (dotted path to a ``Signer``) and its ``OPTIONS``. Empty issues
       unsigned. See :doc:`../how-to/signing`.
   * - ``VAT_ID_CHECK``
     - ``""``
     - Dotted path to a VAT ID check function, such as
       ``"django_xrechnung.vies.check_vat_id"``. Empty offers no check; nothing
       contacts an outside service. See :doc:`../how-to/cross-border`.
   * - ``REQUIRE_VAT_ID_CHECK``
     - ``False``
     - Refuse reverse-charge (AE) and intra-community (K) invoices until the buyer
       VAT ID they name has been checked.
   * - ``PEPPOL_TRANSPORT``
     - ``""``
     - Dotted path to the host's ``Transport`` class for its Peppol access point
       provider. The app never sends on its own. See :doc:`../how-to/peppol`.

``KOSIT_URL`` changes only how a document reaches the validator, not which rules
apply or how a verdict is read: see :doc:`../how-to/install` for what to run and
what the daemon does not check. ``KOSIT_HOME`` stays required either way.

One configuration snapshot is used for all stages of a finalization. XML input,
reports and diagnostics are bounded; hybrid PDF size is capped by ``expanded_bytes``.
Missing tools, corrupt installations and limit violations leave the draft unissued.

Artifacts
---------

Issued XML and PDF, validation reports, and received originals are files, not
database columns. The database keeps their paths and hashes; the bytes go to a
Django storage. Nothing is stored in the database, so the tables stay small and
the documents can be moved onto cheaper storage without touching the schema.

.. list-table:: ``ARTIFACTS`` keys
   :header-rows: 1
   :widths: 20 20 60

   * - Key
     - Default
     - Meaning
   * - ``BACKEND``
     - ``"django"``
     - ``"django"`` for a plain ``FileField``, or ``"filer"`` for django-filer.
   * - ``STORAGE``
     - ``""``
     - Alias in Django's ``STORAGES``. Empty uses the default storage.
   * - ``PATTERN``
     - ``"xrechnung/{kind}/{year}/{name}"``
     - Path within the storage, for either backend.
   * - ``FOLDER``
     - ``""``
     - Media-library folder path. Required by, and only valid for, ``filer``.

``PATTERN`` and ``FOLDER`` accept ``{kind}``, ``{name}``, ``{year}``, ``{month}``,
``{number}`` (the invoice number, sanitised) and ``{pk}``. Any other placeholder
raises ``ImproperlyConfigured`` rather than being written out literally.

The default writes to ``MEDIA_ROOT`` through the default storage:

.. code-block:: python

   DJANGO_XRECHNUNG = {
       "ARTIFACTS": {
           "STORAGE": "archive",
           "PATTERN": "invoices/{year}/{month}/{number}-{kind}.{name}",
       },
   }

   STORAGES = {
       "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
       "archive": {"BACKEND": "storages.backends.s3.S3Storage"},
       "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
   }

django-filer
~~~~~~~~~~~~

Install the extra and name the folder documents are filed under. The folder is
required: without one, invoices would land at the media-library root.

.. code-block:: console

   python -m pip install 'django-xrechnung[filer]'

.. code-block:: python

   DJANGO_XRECHNUNG = {
       "ARTIFACTS": {"BACKEND": "filer", "FOLDER": "XRechnung/{kind}/{year}"},
   }

Files are written to filer's private storage under ``PATTERN``, and registered in
the library under the folders ``FOLDER`` names, which are created as needed. The
two are separate on purpose: ``FOLDER`` is the tree a user browses, ``PATTERN`` is
where the bytes go, and writing every document to one directory would not scale.
Registering a file that is already in the library moves it rather than duplicating
it.

Cataloguing never fails a document. If the library cannot be written to, the file
is still stored and the row still points at it; the failure is logged to the
``django_xrechnung.artifacts`` logger and the invoice or receipt is unaffected.

Changing ``ARTIFACTS`` does not move documents that were already written. The
paths in the database still point at where each one was stored, so a change
applies to what is issued or received next. See :doc:`../how-to/retention` for
moving and retiring stored documents.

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
