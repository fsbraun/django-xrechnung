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

* ``invoice``: the invoice model instance.
* ``lines``: dictionaries with ``position``, ``description``, ``quantity``,
  ``unit_code``, ``unit_price``, ``tax_rate``, ``tax_category``, ``tax_label``, and ``net``.
* ``net`` and ``payable``: amounts formatted with two decimal places.
* ``taxes``: dictionaries with ``category``, German ``label``, formatted ``rate``,
  ``taxable``, and ``amount``. E and AE groups also have ``exemption_reason``;
  AE adds ``exemption_reason_code``. Render these reasons in your template.

Line quantities have three decimal places; unit prices retain up to six. VAT
rates and line net amounts have two. Check long descriptions, multiple pages,
German characters, and mixed VAT rates when changing the template.

Changes affect future finalizations. Stored PDFs remain unchanged. The output is
a separate printable PDF, not PDF/A or a ZUGFeRD/Factur-X document containing XML.
