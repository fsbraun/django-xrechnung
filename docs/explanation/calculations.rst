How totals and mixed VAT are calculated
=======================================

Calculations use ``Decimal`` and round half up to cents. Quantities retain three
decimal places and unit prices up to six, so intermediate precision is kept until
the line net amount is calculated.

For each line, multiply quantity by unit price and round the result to cents.
Group those rounded net amounts by VAT category and rate. Apply the group's VAT
rate to its summed net amount, then round the group's tax to cents. Add group
net and tax totals to obtain the invoice payable amount.

For example, EUR 100.00 at 19% and EUR 100.00 at 7% produce two VAT groups:

.. list-table:: Example totals
   :header-rows: 1

   * - Rate
     - Taxable amount
     - VAT
   * - 19%
     - 100.00
     - 19.00
   * - 7%
     - 100.00
     - 7.00

The invoice net is EUR 200.00, VAT is EUR 26.00, and payable is EUR 226.00.
The XML, PDF, review page, and JSON detail expose separate group totals. Summing
individually rounded per-line taxes could produce a different result; this app
rounds tax at the group level.

Totals are derived data. Saving or deleting lines recalculates them, and
finalization checks that stored totals reconcile. Python integrations should pass
``Decimal`` values rather than binary floating-point amounts, avoid manually
setting totals, and reload invoice instances after changing their lines.
