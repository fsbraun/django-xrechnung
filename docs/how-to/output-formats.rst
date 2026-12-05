Choose CII or a Factur-X PDF
============================

New drafts default to XRechnung UBL and a separate printable PDF. You can choose
CII or a Factur-X hybrid for the same supported invoice data. See
:doc:`../reference/supported-invoices` for the business scope.

Install the optional dependencies
---------------------------------

For standalone CII, install the ``cii`` extra. For a PDF containing the invoice
XML, install ``hybrid`` instead:

.. code-block:: console

   python -m pip install 'django-xrechnung[cii]'
   # Or, for hybrid output:
   python -m pip install 'django-xrechnung[hybrid]'
   python manage.py migrate

Both extras pin drafthorse 2025.2.0 and factur-x 6.8. Hybrid also pins pypdf 6.18.0.
The same local KoSIT/Java installation validates UBL and CII; see :doc:`install`.
Factur-X output uses the EN 16931 profile and the pinned Factur-X 1.09 rules.
Other Factur-X profiles are available for receipt validation, not issuance.

Hybrid output is the format also known as ZUGFeRD: Factur-X 1.0 and ZUGFeRD 2.x are
the same specification. It needs no Java. With the ``hybrid`` extra installed and a
validator configured, a draft set to that format can be finalized.

.. _pdfa-check:

Choose how PDF/A conformance is checked
---------------------------------------

Every hybrid is inspected before it is issued: exactly one attachment named
``factur-x.xml`` with the ``Alternative`` relationship, embedded bytes identical to
the validated XML, the Factur-X XMP properties and extension schema, the PDF/A-3b
identification, and the pinned sRGB output intent. These structural checks are
Python and always run.

They do not judge the rest of PDF/A-3b, such as font embedding, transparency or
colour spaces. ``PDFA_CHECK`` decides whether something independent does:

``"auto"`` (the default)
    veraPDF where ``VERAPDF_JAR`` is configured, otherwise the structural checks
    alone. A project that installed veraPDF keeps checking every PDF with it.

``"structural"``
    Never veraPDF, so no Java. WeasyPrint writes the file as PDF/A-3b and nothing
    at issuance verifies that claim beyond the checks above.

``"verapdf"``
    Always veraPDF. A missing or changed jar prevents finalization.

``evidence["hybrid"]["pdfa_check"]`` records which one applied to an invoice, so a
document issued without veraPDF never looks as if it had passed it.

What makes a PDF conformant is the template and the fonts on the host, not the
invoice's data. The bundled template is put through the pinned veraPDF in this
project's test suite, in German and English, on one page and on many. If you
:doc:`customize the template <customize-pdf>` or change fonts and issue without
veraPDF, run veraPDF over a sample of your own output whenever either changes, for
example in your CI:

.. code-block:: console

   python -m django_xrechnung.verapdf /absolute/path/to/verapdf --java /path/to/java
   java -cp /absolute/path/to/verapdf/cli-1.30.2.jar \
       org.verapdf.apps.GreenfieldCliWrapper --flavour 3b invoice.pdf

Optional: check every PDF with veraPDF
--------------------------------------

Use Java 21 and install the pinned veraPDF 1.30.2 CLI into a new directory:

.. code-block:: console

   python -m django_xrechnung.verapdf /absolute/path/to/verapdf --java /path/to/java

The installer verifies the archive and CLI SHA-256 checksums. To install from a
previously downloaded installer ZIP, add ``--archive /path/to/installer.zip``.
Configure the resulting jar alongside your existing validator settings:

.. code-block:: python

   DJANGO_XRECHNUNG = {
       "KOSIT_HOME": "/absolute/path/to/kosit",
       "JAVA_BIN": "/path/to/java",
       "VERAPDF_JAR": "/absolute/path/to/verapdf/cli-1.30.2.jar",
       "VALIDATOR_TIMEOUT": 180,
   }

Keep both validator installations readable but not writable by the application
user. The jar checksum is checked before each hybrid finalization that uses it. No
checker is downloaded during issuance, and no invoice data is sent to an external
service. UBL and ordinary printable PDFs do not require veraPDF or either output extra.

Select the output on a draft
----------------------------

In Django admin, pick one **Output format**. The three stored fields follow from it,
because only five of their combinations can be issued and the admin should not
ask you to work that out. For Python integrations, set the fields directly, or assign
the same choice through ``invoice.output_format``:

.. code-block:: python

   from django_xrechnung.services import finalize_invoice

   invoice.xml_syntax = "cii"
   invoice.xml_profile = "facturx_en16931"
   invoice.pdf_mode = "facturx"
   invoice.save()
   issued = finalize_invoice(invoice)

``invoice.output_format`` reads and writes the same selection by name
(``xrechnung_ubl``, ``xrechnung_cii``, ``facturx_cii``, ``peppol_ubl``,
``facturx_hybrid``). Peppol BIS Billing 3.0 is UBL only; see :doc:`peppol`.

For standalone XRechnung CII, use ``xml_profile="xrechnung_3"`` and
``pdf_mode="plain"``. For standalone Factur-X CII with a separate printable PDF,
use ``xml_profile="facturx_en16931"`` and ``pdf_mode="plain"``.
Hybrid output requires both CII and the Factur-X EN 16931 profile. Unsupported
combinations fail validation. Format selections are copied to credit/correction
drafts and cannot be changed on a finalized invoice.

Download and inspect the result
-------------------------------

Use the existing XML/PDF download links or API routes. XML downloads contain the
selected syntax; a hybrid PDF contains exactly the stored CII bytes in
``factur-x.xml``. The attachment relationship is ``Alternative``. WeasyPrint writes
PDF/A-3b with embedded fonts, an sRGB output intent, and Factur-X XMP properties.

Every hybrid issuance runs the checks of the attachment, metadata, color profile
and selected XML profile, plus veraPDF conformance checking where
:ref:`configured <pdfa-check>`. The XML is
extracted from the finished PDF and compared byte for byte with the document the
validator accepted, and finalization independently confirms that its SHA-256 equals
the issued ``xml_sha256``. It is not validated a second time: the validator is
deterministic, so re-running it on bytes already proven identical adds nothing. A
rejected PDF, wrong attachment, mismatching embedded XML, or a veraPDF that was
asked for and is missing prevents finalization.

``validation_report`` retains the XML report and ``hybrid_report`` the veraPDF
report, which is empty when veraPDF did not run. ``evidence["hybrid"]`` records
``pdfa_check``, ``attachment_sha256`` and ``embedded_matches_validated``. ``evidence``
records tool/profile identifiers and report/artifact hashes. ``xml_sha256`` and
``pdf_sha256`` identify the issued documents. No reports or bytes are replaced on
repeat finalization. These safeguards are not digital signatures.

When customizing the PDF template, keep the standard invoice fields visible and
verify the resulting layout. Both outputs use one frozen calculated snapshot;
PDF/A conformance itself does not prove that a custom template displays every
invoice field. See :doc:`customize-pdf`.

The underlying tools document their interfaces in the
`WeasyPrint common use cases <https://doc.courtbouillon.org/weasyprint/stable/common_use_cases.html>`_
and `veraPDF CLI guide <https://docs.verapdf.org/cli/validation/>`_.
