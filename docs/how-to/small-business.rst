Invoice as a Kleinunternehmer (§ 19 UStG)
=========================================

Small businesses under § 19 UStG charge no VAT and must say so on the invoice.
EN 16931 has no VAT category of its own for them. Use **Exempt from VAT** (E) at
0 % with the § 19 notice as the exemption reason; the pinned validator accepts
this in XRechnung UBL, XRechnung CII and Factur-X.

Kleinunternehmer do not have to issue e-invoices, but they may, and some
customers (public-sector buyers in particular) ask for them.

Set up the seller
-----------------

Most Kleinunternehmer have a tax number from the Finanzamt but no VAT ID. Enter
the tax number as ``supplier_tax_id``. Without a VAT ID, EN 16931 also needs an
identifier for the seller (BR-CO-26); the tax number works for that too, or a
supplier number the buyer gave you:

.. code-block:: python

   DJANGO_XRECHNUNG["SELLER_DEFAULTS"] = {
       # ...name, address, contact and bank details as usual
       "supplier_tax_id": "12/345/67890",
       "supplier_identifier": "12/345/67890",
   }

If you do have a VAT ID, enter it as ``supplier_vat_id`` instead and leave the
identifier empty.

Write the invoice
-----------------

Set every line to E at 0 % and give the notice once, on the invoice:

.. code-block:: python

   invoice.tax_exemption_reason = "Gemäß § 19 UStG wird keine Umsatzsteuer berechnet."
   invoice.save()
   for line in invoice.line_items.all():
       line.tax_category = "E"
       line.tax_rate = 0
       line.save()

With :doc:`line sources <line-sources>`, pass ``tax_category="E"`` and
``tax_rate=Decimal("0")`` on each ``SourceLine``. In the admin, choose **Exempt
from VAT** on the lines and enter the notice under **VAT exemption**.

The XML carries the notice as the exemption reason (BT-120) of the E breakdown,
and the PDF prints it under the totals, with no VAT charged. Finalization
refuses E lines without a reason. The wording above is the usual one; check it
with your tax adviser.

See :doc:`vat-categories` for how E combines with other categories.
