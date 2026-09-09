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

Setting a standard-rated line to zero does not make it exempt. Select E or AE
explicitly and set its rate to zero. The app does not determine which tax treatment
applies to a transaction.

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

Unsupported categories include zero-rated (Z), outside-scope (O), exports, and
intra-community supplies. Other countries remain outside the supported scope.

The XML rules are described in `BR-E-10
<https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-tc434/BR-E-10/>`_,
`BR-AE-02 <https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-tc434/BR-AE-02/>`_,
and `BR-AE-10 <https://docs.peppol.eu/poacc/billing/3.0/rules/ubl-tc434/BR-AE-10/>`_.
Finalization checks the generated document against the pinned XRechnung KoSIT rules.
