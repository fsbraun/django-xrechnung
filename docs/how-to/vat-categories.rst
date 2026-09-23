Use VAT exemptions and reverse charge
======================================

Choose the VAT category for each invoice line in admin or through the Python
models. The application supports domestic German invoices in EUR with these
categories, including combinations on the same document:

.. list-table:: Line settings
   :header-rows: 1

   * - Category
     - Rate
     - Additional invoice data
   * - S — Standard rated
     - 7 or 19
     - Ordinary seller tax identification.
   * - E — Exempt from VAT
     - 0
     - ``tax_exemption_reason`` explaining the applicable exemption.
   * - AE — Reverse charge
     - 0
     - ``buyer_vat_id`` as well as seller tax identification.
   * - Z — Zero rated
     - 0
     - Nothing. It must **not** have ``tax_exemption_reason``.
   * - K — Intra-community supply
     - 0
     - ``tax_exemption_reason``, ``buyer_vat_id``, and a delivery address.
   * - G — Export, VAT not charged
     - 0
     - ``tax_exemption_reason``.

Setting a standard-rated line to zero does not make it exempt. Select the category
explicitly and set its rate to zero. The app does not determine which tax treatment
applies to a transaction.

.. warning::

   **Zero-rated is not exempt.** Z is the one untaxed category that must not carry
   an exemption reason: the validator rejects the document if it does (BR-Z-10),
   where E, K and G each require one. Treating every zero-rate line as exempt
   produces invoices that are refused.

.. note::

   Z, K and G are **development** features: they are not in the released 0.2.0
   wheel. :doc:`../reference/supported-invoices` has the version matrix.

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

All six can appear on one invoice; that combination is tested against the
validator too.

Outside the scope of VAT (O) is not supported
---------------------------------------------

Category O cannot be expressed in an XRechnung 3.0 document, so it is not offered.

XRechnung's national rule **BR-DE-14** requires the element *VAT category rate*
(BT-119) on every breakdown. EN 16931's **BR-O-10** forbids that element for
category O. Supplying it and omitting it are both rejected, so there is no valid
document to produce. This is a contradiction in the rules, not a gap in this app —
offering O would only let you build invoices that cannot be issued.

Intra-community supplies
------------------------

.. code-block:: python

   line.tax_category = "K"
   line.tax_rate = 0
   line.save()
   invoice.tax_exemption_reason = "Steuerfreie innergemeinschaftliche Lieferung"
   invoice.buyer_vat_id = "DE987654321"
   invoice.delivery_street = "Hafenstraße 9"
   invoice.delivery_postcode = "20457"
   invoice.delivery_city = "Hamburg"
   invoice.save()

The delivery address is what BR-IC-12 insists on: an intra-community supply has to
say where the goods went. See :doc:`references` for the delivery fields.

Note that only German buyers and sellers are supported so far, which limits how
useful K and G currently are — see :doc:`../reference/supported-invoices`. The
categories themselves are validated and ready for the countries slice.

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
lines together. Supply text that covers those lines. It is required at finalization
and appears in the XML and PDF. The app exports the supplied text as BT-120;
it does not select a VATEX code for exempt lines. If you remove or reclassify every
E line, clear the reason before finalizing.

Reverse-charge lines
--------------------

Select **Reverse charge**, set the rate to zero, and fill the buyer's German VAT
ID in the invoice's buyer section. In Python:

.. code-block:: python

   line.tax_category = "AE"
   line.tax_rate = 0
   line.save()
   invoice.buyer_vat_id = "DE987654321"  # Replace with the actual buyer VAT ID.
   invoice.save()

The app supplies ``VATEX-EU-AE`` and the notice
``Steuerschuldnerschaft des Leistungsempfängers (Reverse Charge)`` for the AE
breakdown. Do not enter that notice in ``tax_exemption_reason``; that field is
reserved for category E. You can use both E and AE on one invoice.

The seller still needs a VAT ID or national tax registration number. As with
ordinary invoices, a seller without a VAT ID also needs ``supplier_identifier``.
This implementation requires a buyer VAT ID for reverse charge; the alternative
buyer legal registration identifier allowed by the standard is not implemented.

Review and finalize
-------------------

Review the categories and reasons in the invoice detail page, then finalize using
the usual workflow. E and AE contribute their net amounts and zero VAT to the
payable amount. Each category has its own breakdown, alongside any standard-rated
7% and 19% groups. The JSON detail exposes the reasons within ``vat_breakdown``.

The same rules apply to credit notes and corrected invoices. Their draft-copy
workflow preserves categories, rates, buyer VAT ID, and the exemption reason.
Review those values after changing any copied lines.

Outside-scope (O) is the one category that cannot be used at all, for the reason
given above. Other countries remain outside the supported scope, which limits how
useful K and G are in practice today even though the categories themselves are
supported and validated.

The XML rules are described in `BR-E-10
<https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-tc434/BR-E-10/>`_,
`BR-AE-02 <https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-tc434/BR-AE-02/>`_,
and `BR-AE-10 <https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-tc434/BR-AE-10/>`_.
Finalization checks the generated document against the pinned XRechnung KoSIT rules.
