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
* ``title``: the document's heading, "Invoice", "Credit note" or "Corrected
  invoice", in the document language.
* ``supplier_address`` and ``buyer_address``: the lines of each postal address,
  street first and the country last, with postcode and town in the order the
  address's country writes them (see below). ``delivery_address`` is the same for
  the delivery address, without the country when it is the buyer's; it is empty
  when there is none.
* ``dates``: ``invoice``, ``service``, ``due`` and ``preceding``, each formatted
  for the document language, or ``""``.
* ``lines``: dictionaries with ``position``, ``description``, ``quantity``,
  ``unit_code``, ``unit_label`` (a short name such as "Std." for common units, otherwise
  the code), ``unit_price``, ``tax_rate``, ``tax_category``, ``tax_label``, and ``net``.
* ``net``, ``payable`` and ``tax_inclusive``: amounts.
* ``discounts``: one dictionary per cash discount, with ``pay_by`` (formatted),
  ``percentage``, ``base`` (``None`` when the whole amount is discounted),
  ``amount`` and ``payable``. ``invoice.payment_terms`` never contains the
  machine-readable discount lines.
* ``taxes``: dictionaries with ``category``, a translated ``label``, ``rate``,
  ``taxable``, and ``amount``. E, AE, K, G and O groups also have
  ``exemption_reason``, and ``exemption_reason_code`` where there is one. Render
  these reasons in your template. An O group has no rate on the invoice.

Every number and date arrives as text already formatted for the document
language: ``1.234,50`` and ``09.09.2026`` in German, ``1,234.50`` and
``9 September 2026`` in English. Amounts have two decimals. Quantities, unit
prices and rates show the decimals they have and no trailing zeros: ``2``,
``1,5``, ``49,90``, ``19 %``. Do not format them again.

Writing the PDF in another language
-----------------------------------

Set ``document_locale`` on the invoice and the PDF is written in that language:
German (``de``), English (``en``), French (``fr``), Dutch (``nl``), Italian
(``it``), Spanish (``es``) or Polish (``pl``). It is a property of the
**document**, not of whoever is looking at it: a reader whose browser asks for
English still gets the document as it was issued, and re-rendering is
reproducible.

The bundled template marks every word with ``{% translate ... context "invoice
PDF" %}``, so a copy of it stays translated. ``label`` and ``tax_label`` are lazy
strings resolved during rendering; call ``str()`` on one only inside the template.

Only what the buyer reads is translated into French, Dutch, Italian, Spanish and
Polish: the PDF, the VAT notices and the unit abbreviations. The admin is German
and English. Country names are German and English only; a PDF in another
language names the country in English, as international post accepts.

``exemption_reason`` is the legal text that also goes into the XML. It follows the
document language too, so the XML and the PDF state the same notice. Set
``tax_exemption_reason`` on the invoice to choose your own wording for exempt,
intra-community and export lines; reverse charge and "not subject to VAT" always
use their standard notice, see :doc:`vat-categories`.

With a VAT accounting currency (``tax_currency``), ``invoice.tax_currency``,
``tax_accounting`` (the VAT total converted into it) and ``exchange_rate`` are
available as well; see :doc:`cross-border`.

Addresses
~~~~~~~~~

Most of Europe writes the postcode before the town (``10115 Berlin``). The United
Kingdom, Ireland and Malta write it on a line of its own after the town; the
United States, Canada, Australia, New Zealand, India, Singapore and Latvia after
the town on the same line. Every other country gets the European order.

Check long descriptions, multiple pages, accented characters, and mixed VAT
rates when changing the template.

Changes affect future finalizations. Stored PDFs remain unchanged. The default is a separate printable PDF. For validated PDF/A-3b with embedded
CII, select the hybrid mode described in :doc:`output-formats`. Template changes
are subject to the same runtime checks. Those include veraPDF only where it is
configured, so check a changed template's hybrid output with veraPDF yourself
otherwise: see :ref:`pdfa-check`.
