Customize the PDF invoice
=========================

Copy the bundled ``django_xrechnung/templates/django_xrechnung/invoice_pdf.html``
to ``templates/django_xrechnung/invoice_pdf.html`` in your project. Add that project
template directory to ``TEMPLATES[0]["DIRS"]`` so Django finds your override first.
Edit the copied template and finalize a new draft to inspect the result.

Use inline CSS and installed system fonts. The default template uses DejaVu Sans,
A4 pages, repeating table headers, and page numbers. Resource fetching is disabled,
including external stylesheets, remote images, and local file URLs. Keep Django
autoescaping enabled for invoice data.

The template receives:

* ``invoice``: a frozen copy of invoice business fields, calculated totals,
  display labels and the preceding invoice number/date. Read attributes as before;
  ORM methods and related-object queries are not available in this rendering snapshot.
* ``lines``: dictionaries with ``position``, ``description``, ``quantity``,
  ``unit_code``, ``unit_label`` (a short name such as "Std." for common units, otherwise
  the code), ``unit_price``, ``tax_rate``, ``tax_category``, ``tax_label``, and ``net``.
* ``net`` and ``payable``: amounts formatted with two decimal places.
* ``discounts``: one dictionary per cash discount, with ``pay_by`` (a date),
  ``percentage``, ``base`` (``None`` when the whole amount is discounted),
  ``amount`` and ``payable``, all but the date formatted with two decimal places.
  ``invoice.payment_terms`` never contains the machine-readable discount lines.
* ``taxes``: dictionaries with ``category``, a translated ``label``, formatted
  ``rate``, ``taxable``, and ``amount``. E, AE, K and G groups also have
  ``exemption_reason``; AE, K and G add ``exemption_reason_code``. Render these
  reasons in your template.

Writing the PDF in another language
-----------------------------------

Set ``document_locale`` on the invoice and the PDF is rendered in that language.
It is a property of the **document**, not of whoever is looking at it: a reader
whose browser asks for English still gets the document as it was issued, and
re-rendering is reproducible.

``label`` and ``tax_label`` follow that language, so a translated template gets
translated labels without you mapping anything. They are lazy strings resolved
during rendering — call ``str()`` on one only inside the template.

Two things deliberately do **not** follow it:

* ``invoice.document_title`` is German ("Rechnung", "Gutschrift"). Derive your own
  heading from ``invoice.invoice_type`` if you need another language.
* ``exemption_reason`` is the legal text that also goes into the XML, so it must
  not vary by language. Set ``tax_exemption_reason`` on the invoice to choose the
  wording for exempt, intra-community and export lines; it is stored with the
  invoice and appears in both the PDF and the document. Reverse charge keeps a
  fixed German statement, because that field is shared across categories and using
  it for reverse charge would overwrite the reason on an invoice that also has
  exempt lines.

Line quantities have three decimal places; unit prices retain up to six. VAT
rates and line net amounts have two. Check long descriptions, multiple pages,
German characters, and mixed VAT rates when changing the template.

Changes affect future finalizations. Stored PDFs remain unchanged. The default is a separate printable PDF. For validated PDF/A-3b with embedded
CII, select the hybrid mode described in :doc:`output-formats`. Template changes
are subject to the same runtime checks. Those include veraPDF only where it is
configured, so check a changed template's hybrid output with veraPDF yourself
otherwise: see :ref:`pdfa-check`.
