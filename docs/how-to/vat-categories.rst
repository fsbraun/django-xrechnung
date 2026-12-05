Use VAT exemptions and reverse charge
======================================

Choose the VAT category for each invoice line in admin or through the Python
models. The application supports these categories, including combinations on the same document:

.. list-table:: Line settings
   :header-rows: 1

   * - Category
     - Rate
     - Additional invoice data
   * - S — Standard rated
     - Above zero; a rate of the seller's country, see below
     - Ordinary seller tax identification.
   * - E — Exempt from VAT
     - 0
     - ``tax_exemption_reason`` explaining the applicable exemption, or a
       ``tax_exemption_code``, or both.
   * - AE — Reverse charge
     - 0
     - ``buyer_vat_id`` as well as seller tax identification.
   * - Z — Zero rated
     - 0
     - Nothing. It must **not** have ``tax_exemption_reason``.
   * - K — Intra-community supply
     - 0
     - ``buyer_vat_id`` and a delivery address. ``tax_exemption_reason`` is
       optional.
   * - G — Export, VAT not charged
     - 0
     - Nothing. ``tax_exemption_reason`` is optional.
   * - O — Not subject to VAT
     - 0, not written to the XML
     - ``supplier_identifier``. Not available in XRechnung; see below.

Setting a standard-rated line to zero does not make it exempt. Select the category
explicitly and set its rate to zero. The app does not determine which tax treatment
applies to a transaction.

.. warning::

   **Zero-rated is not exempt.** Z is the one untaxed category that must not carry
   an exemption reason: the validator rejects the document if it does (BR-Z-10),
   where E, AE, K, G and O each require one. Treating every zero-rate line as
   exempt produces invoices that are refused.

Standard rates by country
-------------------------

The app knows the standard and reduced rates of the EU member states, Norway,
Switzerland and the United Kingdom, with the date each took effect. A
standard-rated line whose rate is not one of the seller's country on the
service date (or the invoice date, without one) gets a **warning** on the review
page, in the admin and in the JSON detail. It does not stop the invoice: rates
change, and an invoice at a new rate must not wait for this table. A rate of
zero under S is still an error.

A consumer in another member state (no buyer VAT ID) may be charged their own
country's rate under the One-Stop Shop, so that rate raises no warning either.
Whether the OSS threshold applies is for the seller to decide; the app does not
track sales across invoices.

The table holds the national rates, including super-reduced and parking rates.
Regional rates, such as those of Corsica, the Azores or Madeira, are left out, so
a seller there sees a warning for their own rate. The table begins for each
country where it was checked; an invoice dated before that gets no warning at
all.

Check the table against the Commission
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The European Commission's Taxes in Europe Database (TEDB) records the rates the
member states report. Compare the table with it:

.. code-block:: console

   python manage.py xrechnung_vat_rates
   python manage.py xrechnung_vat_rates --date 2027-01-01 --country FR --country AT

The command contacts ``ec.europa.eu``; nothing else in the app does. It prints
each difference and exits with status 1 if there is one, so it can run in a
scheduled job. It covers the EU member states only; Norway, Switzerland and the
United Kingdom are not in TEDB. The regional rates the table leaves out on
purpose, and the national ones TEDB does not list (such as Ireland's 4.8 percent
livestock rate), are recorded with their reasons in ``django_xrechnung.tedb``.
TEDB's history is less reliable than its present, so treat differences for past
dates with care.

Notices and exemption codes
---------------------------

Every untaxed breakdown except Z carries a VATEX code (BT-121) and a notice
(BT-120), which Article 226 of the VAT Directive asks for:

.. list-table::
   :header-rows: 1

   * - Category
     - Code
     - Notice without a reason of your own (English / German)
   * - AE
     - ``VATEX-EU-AE``
     - Reverse charge / Steuerschuldnerschaft des Leistungsempfängers (Reverse
       Charge)
   * - K
     - ``VATEX-EU-IC``
     - Exempt intra-Community supply (Article 138 of Directive 2006/112/EC) /
       Steuerfreie innergemeinschaftliche Lieferung (Art. 138 MwStSystRL)
   * - G
     - ``VATEX-EU-G``
     - Exempt export (Article 146 of Directive 2006/112/EC) / Steuerfreie
       Ausfuhrlieferung (Art. 146 MwStSystRL)
   * - O
     - ``VATEX-EU-O``
     - Not subject to VAT / Nicht steuerbar
   * - E
     - ``tax_exemption_code``, if given
     - Exempt from VAT under Article … of Directive 2006/112/EC / Steuerfrei
       nach Art. … MwStSystRL

The notice is in the invoice's **document language** (``document_locale``), in
the XML and on the PDF alike. It is fixed when the invoice is issued, so
re-rendering never changes it. ``tax_exemption_reason`` replaces the notice for
E, K and G; AE and O always use their own, because that field is shared and
would otherwise turn the reverse-charge notice into the exemption reason.

``tax_exemption_code`` offers the VAT Directive codes of the VATEX list
(articles 132, 135, 143, 144, 146, 148, 151, 153, 159, 309 and 79(c)) and
``VATEX-FR-FRANCHISE`` for French small businesses. It applies to the E lines
only.

.. note::

   Z, K and G were added in **0.3.0**. They are not available in 0.2.0;
   :doc:`../reference/supported-invoices` has the version matrix.

Where these rules come from
---------------------------

There is no reliable written source for them that this project relies on, so each
one was established by putting a real document through the pinned validator and
recording which rules it broke. The rule identifiers below are the validator's own,
and the test suite asserts each of them.

.. list-table:: What the validator demands
   :header-rows: 1

   * - Category
     - Reason
     - Also
   * - Z
     - forbidden (BR-Z-10)
     - --
   * - E
     - required (BR-E-10)
     - --
   * - AE
     - required (BR-AE-10)
     - buyer VAT ID (BR-AE-02)
   * - K
     - required (BR-IC-10)
     - buyer VAT ID (BR-IC-02), delivery address (BR-IC-12)
   * - G
     - required (BR-G-10)
     - --
   * - O
     - required (BR-O-10)
     - no VAT rate (BR-O-05), no VAT IDs (BR-O-02), no other category
       (BR-O-11, BR-O-12)

"Reason" means a code or a text; the app always writes the code for AE, K, G
and O. All six categories other than O can appear on one invoice; that
combination is tested against the validator too.

Not subject to VAT (O)
----------------------

Use O for a supply outside the scope of EU VAT, typically a service to a business
outside the EU. The app writes no VAT rate and no VAT ID for the seller or the
buyer, as EN 16931 demands, so the seller needs ``supplier_identifier`` instead
(BR-CO-26). An invoice with O lines can have no lines of another category.

O works in every output format except XRechnung. XRechnung's national rule
**BR-DE-14** requires the element *VAT category rate* (BT-119) on every breakdown;
EN 16931's **BR-O-10** forbids it for category O. Supplying it and omitting it
are both rejected, so the XRechnung profile refuses O lines before issuing. Issue
such an invoice as Factur-X.

.. code-block:: python

   invoice.output_format = "facturx_cii"
   invoice.supplier_identifier = "HRB 12345"
   invoice.save()
   line.tax_category = "O"
   line.tax_rate = 0
   line.save()

Intra-community supplies
------------------------

.. code-block:: python

   line.tax_category = "K"
   line.tax_rate = 0
   line.save()
   invoice.buyer_vat_id = "FR00123456789"
   invoice.delivery_street = "Hafenstraße 9"
   invoice.delivery_postcode = "20457"
   invoice.delivery_city = "Hamburg"
   invoice.save()

The delivery address is what BR-IC-12 insists on: an intra-community supply has to
say where the goods went. See :doc:`references` for the delivery fields.
:doc:`cross-border` shows the buyer's side of the address and VAT ID.

Exempt lines
------------

On a draft invoice, select **Exempt from VAT** for the relevant lines and set
their rates to zero. In the invoice's **VAT exemption** section, enter the reason
or legal basis for the exemption. In Python:

.. code-block:: python

   line.tax_category = "E"
   line.tax_rate = 0
   line.save()
   invoice.tax_exemption_reason = "Your applicable exemption reason or legal basis"
   invoice.save()

The reason applies to the invoice's entire E breakdown, which groups all exempt
lines together. Supply text that covers those lines, an exemption code, or both:

.. code-block:: python

   invoice.tax_exemption_code = "VATEX-EU-132-1I"  # education, Art. 132(1)(i)
   invoice.save()

The reason is BT-120 and the code BT-121. With a code and no reason, the invoice
states the article the code cites, in the document language. If you remove or
reclassify every E line, clear both before finalizing.

Reverse-charge lines
--------------------

Select **Reverse charge**, set the rate to zero, and fill the buyer's VAT ID in
the invoice's buyer section. In Python:

.. code-block:: python

   line.tax_category = "AE"
   line.tax_rate = 0
   line.save()
   invoice.buyer_vat_id = "DE987654321"  # Replace with the actual buyer VAT ID.
   invoice.save()

The app supplies ``VATEX-EU-AE`` and the reverse-charge notice in the document
language for the AE breakdown. Do not enter that notice in
``tax_exemption_reason``; that field is for categories E, K and G. You can use
both E and AE on one invoice.

The seller still needs a VAT ID or national tax registration number. As with
ordinary invoices, a seller without a VAT ID also needs ``supplier_identifier``.
This implementation requires a buyer VAT ID for reverse charge; the alternative
buyer legal registration identifier allowed by the standard is not implemented.

Review and finalize
-------------------

Review the categories and reasons in the invoice detail page, then finalize using
the usual workflow. E and AE contribute their net amounts and zero VAT to the
payable amount. Each category has its own breakdown, alongside the standard-rated
groups. The JSON detail exposes the reasons within ``vat_breakdown``.

The same rules apply to credit notes and corrected invoices. Their draft-copy
workflow preserves categories, rates, buyer VAT ID, and the exemption reason.
Review those values after changing any copied lines.

Which category applies is a tax question the app does not decide. For a first
answer under the general EU rules, see :ref:`suggest-a-category`.

The XML rules are described in `BR-E-10
<https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-tc434/BR-E-10/>`_,
`BR-AE-02 <https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-tc434/BR-AE-02/>`_,
and `BR-AE-10 <https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-tc434/BR-AE-10/>`_.
Finalization checks the generated document against the pinned XRechnung KoSIT rules.
