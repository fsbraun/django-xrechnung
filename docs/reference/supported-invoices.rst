Supported invoices
==================

This is the application's supported subset, not a complete description of the
XRechnung standard.

These restrictions apply to creating outgoing invoices. The separate
:doc:`receipt services <receipts>` retain incoming bytes, including malformed
and unsupported documents. Receipt validation uses the pinned validator for
UBL/CII XRechnung and documented Factur-X profiles, including XML extracted
from PDFs. Read-only parsed fields and Decimal reconciliation cover the current
outbound arithmetic subset. Broader documents retain their asserted values and
unsupported XML paths; unsupported calculations are reported explicitly.

.. list-table:: Accepted finalization values
   :header-rows: 1

   * - Property
     - Supported value
   * - Format
     - XRechnung 3.0.2 UBL 2.1 or CII; Factur-X 1.09 EN 16931 CII, optionally embedded in PDF/A-3b. Types 380, 381 and 384.
   * - Parties / currency
     - Seller, buyer and delivery address in any country of the EN 16931 code list. The invoice is in the seller's VAT accounting currency, or in another offered currency with that one as BT-6 and an exchange rate (European currencies plus AUD, CAD, CNY, HKD, INR, NZD, SGD, TRY, USD and ZAR); see :doc:`../how-to/cross-border`
   * - VAT
     - S at any rate above zero, with a warning when the rate is not one of the seller's country; Z (zero rated), E (exempt, with a reason or VATEX code), AE (reverse charge), K (intra-community) and G (export) at 0%; mixed categories supported; O (not subject to VAT) on its own, in every format except XRechnung, see :doc:`../how-to/vat-categories`. Kleinunternehmer (§ 19 UStG) use E, see :doc:`../how-to/small-business`
   * - Quantities / prices
     - Positive quantities (minimum 0.001), nonnegative unit prices
   * - Line allowances / charges
     - Any number per line, with an optional base amount and percentage; the line net must stay at or above zero
   * - Payable amount
     - Positive; monetary totals fit 12 digits including two decimal places
   * - Units
     - Any UN/ECE Recommendation 20 or 21 code the pinned rules accept (BR-CL-23); common units print by name on the PDF
   * - Electronic addresses
     - Every scheme of the official list (BR-CL-25); email, Leitweg-ID, GLN, VAT IDs and the common national registers are format-checked; see :doc:`../how-to/electronic-addresses`
   * - Payment
     - SEPA credit transfer (58), SEPA direct debit (59), or card (48); see :doc:`../how-to/payment-means` for required fields
   * - Cash discount (Skonto)
     - Any number of graded discounts on invoices and corrections, written as XRechnung BR-DE-18 lines in BT-20; see :doc:`../how-to/cash-discounts`

Finalization requires party names and street/city addresses, with a postcode
in the format of the address's country where it has one, the actual
service/delivery date, and a due date or payment terms. XRechnung additionally
requires the seller's contact name/phone/email, the buyer reference, both
electronic addresses and every postcode. Seller identification requires a VAT
ID or national tax ID; without a VAT ID, ``supplier_identifier`` is also
required. VAT IDs start with the issuing country's code (BR-CO-09) and follow
its national format where the app knows it.

The recipient supplies the buyer reference (for example a Leitweg-ID) and its
actual electronic address. Passing validation does not establish that a recipient
accepts a particular reference, payment instruction, or VAT treatment.

Credit notes and corrected invoices reference an existing finalized invoice; see
:doc:`../how-to/adjustments`. Credit amounts remain positive.

Exempt lines require a reason or an exemption code; reverse-charge and
intra-community lines require the buyer VAT ID. See
:doc:`../how-to/vat-categories` for the category rules.

Lines carry discounts and surcharges; see :doc:`../how-to/allowances`. They are
folded into the line net amount and take the line's VAT category and rate.
Document-level allowances and charges, which carry a VAT category of their own,
are not yet supported.

Transmission integrations are not supported. O cannot be issued as XRechnung,
which is not a gap but a contradiction in the rules: see
:doc:`../how-to/vat-categories`.

Supporting documents can be embedded or referenced by URL; see
:doc:`../how-to/attachments`. Payment by SEPA credit transfer, SEPA direct debit
and card is supported; see :doc:`../how-to/payment-means`.

PDFs default to separate printable documents. Optional Factur-X output embeds
CII in a PDF/A-3b invoice, checked structurally and optionally with veraPDF. Other hybrid
profiles are not supported. See :doc:`../how-to/output-formats`.

What is in which version
------------------------

This table compares capabilities in 0.3.0 and 0.4.0. The 0.3.0 column was checked
against the ``0.3.0`` tag. The inbound review column describes 0.4.0.

.. list-table::
   :header-rows: 1

   * - Capability
     - 0.3.0
     - 0.4.0 (these docs)
     - Inbound review
   * - VAT S, E, AE
     - Yes
     - Yes
     - Parsed and reconciled
   * - VAT Z, K, G
     - Yes
     - Yes
     - Not reconciled
   * - Line allowances and charges
     - Yes
     - Yes
     - Retained, not reconciled
   * - Prepaid, rounding, instalments
     - Yes
     - Yes
     - Parsed where present
   * - Order/contract references, delivery party
     - Yes
     - Yes
     - Parsed where present
   * - Supporting documents (attachments)
     - Yes
     - Yes
     - Retained; no effect on totals
   * - SEPA direct debit, card payment
     - Yes
     - Yes
     - Parsed where supported
   * - Seller profiles, number series, hooks
     - Yes
     - Yes
     - Not applicable
   * - Writable JSON API
     - Yes
     - Yes
     - Not applicable
   * - Host line sources with provenance
     - Yes
     - Yes
     - Not applicable
   * - Per-invoice PDF language
     - German or English labels; see :doc:`../how-to/customize-pdf`
     - German or English labels; see :doc:`../how-to/customize-pdf`
     - Not applicable
   * - Unit codes
     - C62, HUR, DAY, KGM
     - Any UN/ECE Recommendation 20 or 21 code
     - Parsed
   * - Electronic addresses
     - Email only
     - Email, Leitweg-ID, VAT ID, GLN; see :doc:`../how-to/electronic-addresses`
     - Parsed with scheme
   * - Cash discounts (Skonto)
     - No
     - Yes; see :doc:`../how-to/cash-discounts`
     - Retained in the payment terms text, not interpreted
   * - macOS hosts
     - No
     - Yes
     - Yes; no memory limit for the isolated worker

.. note::

   Outbound has grown faster than inbound reconciliation, and the last column says
   where. "Retained" means the document and its evidence are kept and officially
   validated; it does not mean this application has checked the arithmetic. Those
   are different claims and the receipt review keeps them apart — see
   :doc:`receipts`.

Pinned validation artifacts
---------------------------

The installer pins `KoSIT validator 1.6.3
<https://github.com/itplr-kosit/validator/releases/tag/v1.6.3>`_ and the
`XRechnung 3.0.2 bundle dated 2026-08-31
<https://github.com/itplr-kosit/validator-configuration-xrechnung/releases/tag/v2026-08-31>`_.
Checksums and archive URLs are defined in ``django_xrechnung/kosit.py``.
The :ref:`Java-free backend <validate-without-java>` runs the rules from that same
bundle; ``--rules-only`` installs the bundle without the validator.
The upstream `XRechnung specification
<https://xeinkauf.de/xrechnung/versionen-und-bundles/>`_ describes the full standard.
