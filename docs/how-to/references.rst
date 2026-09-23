Reference an order, contract or delivery
========================================

Many buyers — public-sector ones especially — will only match an invoice to their
own paperwork if it carries the right reference. All of these are optional, and an
invoice that sets none of them looks exactly as it did before.

Paperwork references
--------------------

.. code-block:: python

   invoice.order_reference = "PO-4711"            # BT-13, the buyer's order
   invoice.sales_order_reference = "SO-99"        # BT-14, your own order number
   invoice.contract_reference = "V-2026-08"       # BT-12
   invoice.project_reference = "PRJ-17"           # BT-11
   invoice.despatch_advice_reference = "LS-123"   # BT-16, the delivery note
   invoice.receiving_advice_reference = "WE-456"  # BT-15
   invoice.tender_reference = "LOS-3"             # BT-17, tender or lot
   invoice.save()

Do not confuse these with the **buyer reference** (BT-10, ``buyer_reference``),
which is the Leitweg-ID a German public authority routes on and which finalization
already requires.

Where it went
-------------

When the goods or services went somewhere other than the buyer's own address, say
so:

.. code-block:: python

   invoice.delivery_name = "Lager Nord"            # BT-70
   invoice.delivery_location_id = "LOC-7"          # BT-71
   invoice.delivery_street = "Hafenstraße 9"       # BT-75
   invoice.delivery_postcode = "20457"             # BT-78
   invoice.delivery_city = "Hamburg"               # BT-77
   invoice.save()

A name on its own is fine — a named site with no address is a perfectly good thing
to state. An address, however, must say which country (BR-57), which is why
``delivery_country`` has a default of ``DE``.

That default is also why the address is written only once you have filled in a
street, postcode or city. A country code on its own is not a delivery address, and
emitting one would tell the recipient something you never said.

What the recipient sees
-----------------------

UBL writes ``cac:OrderReference``, the despatch, receipt, originator and contract
references, ``cac:ProjectReference``, and the delivery location and party inside
``cac:Delivery``. CII fills the matching agreement and delivery fields, including
``ShipToTradeParty``. The PDF lists the delivery address and the references a
reader is likely to want, and the invoice JSON reports them under ``references``
and ``delivery``.
