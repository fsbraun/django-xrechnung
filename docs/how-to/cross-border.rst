Invoice across borders
======================

The seller, the buyer and the delivery address can be in any country the
EN 16931 code list knows. This guide shows what changes when they are not all in
Germany, and what the app checks before the official validator sees the invoice.

A German seller billing a French company
----------------------------------------

Give the buyer's country, an address in that country's format and the buyer's
VAT ID. For a B2B service the buyer usually owes the VAT, so the line is reverse
charge (``AE``):

.. code-block:: python

   invoice.buyer_name = "Exemple SARL"
   invoice.buyer_street = "1 rue de Rivoli"
   invoice.buyer_postcode = "75001"
   invoice.buyer_city = "Paris"
   invoice.buyer_country = "FR"
   invoice.buyer_vat_id = "FR00123456789"
   invoice.save()

   line = invoice.line_items.get()
   line.tax_category, line.tax_rate = "AE", 0
   line.save()

Which category applies is a tax question, not one the app decides; see
:doc:`vat-categories`. The invoice carries the reverse-charge notice and the
``VATEX-EU-AE`` code on its own. Set ``invoice.document_locale = "en"`` and the
notice reads "Reverse charge" instead of the German wording, in the XML as on
the PDF.

.. _suggest-a-category:

Suggest a category
------------------

``suggest_category`` applies the general EU place-of-supply rules to the two
countries, and says why:

.. code-block:: python

   from django_xrechnung.vat import suggest_category

   suggestion = suggest_category(
       "DE", "FR", supply="services", buyer_vat_id="FR00123456789"
   )
   suggestion.category      # "AE"
   suggestion.explanation   # "A service to a business in another member state …"

.. list-table::
   :header-rows: 1

   * - Buyer
     - Goods
     - Services
   * - Same country
     - S
     - S
   * - Business in another member state
     - K (Art. 138)
     - AE (Art. 44, 196)
   * - Consumer in another member state
     - S (seller's rate, or the buyer's under OSS)
     - S
   * - Business outside the EU
     - G (Art. 146)
     - O (Art. 44)
   * - Consumer outside the EU
     - G
     - S (Art. 45)

A buyer counts as a business when it has a VAT ID; pass ``business=True`` for a
company outside the EU, which usually has none. Northern Ireland (``XI``) is in
the EU for goods only. For a seller outside the EU the function returns None.

It is a suggestion. Special rules decide many real cases: a domestic reverse
charge such as §13b UStG, services connected with land, events and transport,
and whether the OSS threshold is reached. The admin shows the suggestion under
**VAT hints**, the JSON detail returns it as ``suggested_tax_category``, and a
line source can leave the category to it; see :doc:`line-sources`.

Sellers outside Germany
-----------------------

``supplier_country`` takes any country too, and so do seller profiles and
``SELLER_DEFAULTS``. An Austrian seller can issue an XRechnung to a German
authority, and a French or Polish seller can issue Factur-X.

Two things follow from the seller's country:

* **Currency.** The VAT has to be stated in the currency the seller accounts for
  VAT in: EUR in the euro area, PLN in Poland, CHF in Switzerland, and so on
  (Article 230 of the VAT Directive). Invoice in it, or see below.
* **VAT rates.** A standard-rated line should carry a rate of the seller's
  country. The app knows the rates of the EU, Norway, Switzerland and the United
  Kingdom by date, and warns about any other rate without blocking the invoice;
  see :doc:`vat-categories`.

Invoice in another currency
---------------------------

A German seller can invoice a US customer in dollars. The amounts stay in USD,
and the VAT total is also stated in EUR, the VAT accounting currency (BT-6),
converted at the rate the seller's VAT law prescribes:

.. code-block:: python

   invoice.currency = "USD"
   invoice.tax_currency = "EUR"
   invoice.tax_exchange_rate = Decimal("0.9123")  # EUR for one USD
   invoice.save()

The XML carries ``TaxCurrencyCode`` and a second VAT total in EUR (BT-111),
rounded to the cent; the PDF adds a line such as "USt. in EUR (1 USD = 0.9123
EUR)". Which rate applies, and on which date, is for the seller to establish.
Leave both fields empty for an invoice in the accounting currency itself.

A seller in a country the app does not know may invoice in any offered currency
without a VAT accounting currency.

What is checked by country
--------------------------

.. list-table::
   :header-rows: 1

   * - Field
     - Check
   * - VAT IDs (``supplier_vat_id``, ``buyer_vat_id``)
     - Must start with the country code of the issuing state (BR-CO-09; Greece
       uses ``EL``). EU member states, Switzerland, Norway and the United Kingdom
       are also checked against their national format. Enter them without spaces.
   * - Postcodes
     - Checked against the format of the address's own country, for most European
       countries. A country without a known format accepts any postcode, or none.
   * - IBANs (``payment_account``, ``debited_account``)
     - Check digits, and the length of the country's IBAN for the SEPA area.
   * - Electronic addresses
     - Every scheme on the official list; see :doc:`electronic-addresses`.

Check the buyer's VAT ID
------------------------

For reverse charge and intra-community supplies, the seller should confirm the
buyer's VAT ID. The app can do that through a service you configure; it never
contacts one on its own, because checking sends the VAT IDs out of your system:

.. code-block:: python

   DJANGO_XRECHNUNG = {
       "VAT_ID_CHECK": "django_xrechnung.vies.check_vat_id",
       # Optional: refuse AE and K invoices whose buyer VAT ID was not checked.
       "REQUIRE_VAT_ID_CHECK": True,
   }

``django_xrechnung.vies.check_vat_id`` asks the European Commission's VIES
service, sending the seller's VAT ID as the requester so that VIES returns a
consultation number. Any function with the same signature works instead; see
:func:`~django_xrechnung.services.check_buyer_vat_id`.

Run the check from the admin action **Check buyer VAT IDs**, the JSON endpoint
``POST api/invoices/<id>/check-vat-id/``, or ``check_buyer_vat_id(invoice)``. The
result is stored with the draft, together with the ID it checked:

* A result that says the ID is invalid stops a reverse-charge or
  intra-community invoice from being issued.
* A result for an ID the buyer no longer has counts as no check.
* When the invoice is issued, the result becomes part of its evidence
  (``evidence["buyer_vat_check"]``).

XRechnung asks for more than Factur-X
-------------------------------------

The fields every invoice needs are the ones EN 16931 and Article 226 of the VAT
Directive ask for: both parties' names and addresses, with a postcode where the
country has postcodes. XRechnung adds its own rules (BR-DE) on top: the buyer
reference, the seller's contact name, phone and email, both electronic
addresses, and a postcode on every address. A Factur-X invoice can leave those
out.

The app checks the requirements of the selected output format before issuing,
so a missing field shows up while the draft is edited, not in a validation
report.
