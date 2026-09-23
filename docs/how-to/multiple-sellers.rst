Bill for more than one seller
=============================

One installation can issue invoices for several legal entities. A **seller
profile** holds one entity's details and payment instructions; creating a draft
copies those values onto the invoice.

If you bill for a single entity and have been using the ``SELLER_DEFAULTS``
setting, nothing changes: that setting still fills new drafts, and you can ignore
this page until you need a second seller.

Create a profile
----------------

In the admin, under **Seller Profiles**, or from Python:

.. code-block:: python

   from django_xrechnung.models import SellerProfile

   seller = SellerProfile.objects.create(
       name="Müller & Söhne GmbH",          # internal label, never exported
       supplier_name="Müller & Söhne GmbH",  # what appears on the invoice
       supplier_vat_id="DE123456789",
       supplier_street="Musterstraße 1",
       supplier_postcode="10115",
       supplier_city="Berlin",
       payment_account="DE89370400440532013000",
   )

``name`` is how you recognise the profile in a list; everything else is copied
onto the drafts it fills. Setting ``is_active=False`` retires a profile: it keeps
its invoices and stays readable, but no longer appears when creating a draft.

Values are copied, never followed
---------------------------------

A draft inherits the profile's values at the moment it is created. The issued
invoice then keeps them permanently — it does **not** read them back through the
``seller`` link.

This matters more than it sounds. Correcting a typo in a profile two years from
now must not change what an already-issued document says, because that document
is the record of what was sent. The ``seller`` link records *which* entity issued
an invoice, for access and numbering; every value that reaches the XML is a copy.

Say who may act for a seller
----------------------------

Add memberships, in the admin on the profile or from Python:

.. code-block:: python

   from django_xrechnung.models import SellerMembership

   SellerMembership.objects.create(seller=seller, user=colleague)

Membership is **additional** to the access you already had. A user sees an invoice
if they own it, or belong to its seller, or hold ``manage_all_invoices``. So
existing single-owner setups keep working exactly as before, and a shared seller
can be worked by a colleague without transferring ownership of each invoice or
handing out a manage-all permission.

.. note::

   Membership grants access to a seller's invoices. It does not grant the
   :doc:`permissions <permissions>` to view or finalize anything at all — a member
   still needs ``view_xrechnunginvoice``, and ``finalize_xrechnunginvoice`` to
   issue. Membership decides *which* invoices, permissions decide *what* they may
   do with them.

Inboxes
-------

An inbox can be mapped to a seller with the same ``seller`` field, so incoming
documents addressed to one entity are kept apart from another's. The mapping is
optional; an unmapped inbox behaves exactly as it always has.

Upgrading an existing installation
----------------------------------

The migration creates one profile from your ``SELLER_DEFAULTS``, if that setting
names a ``supplier_name``, so you have something to select.

It deliberately does **not** attach your existing invoices to it. Doing so would
assert that whoever your settings name today issued everything already in the
database, which is a guess about the past — and on an installation whose settings
changed, or that billed for more than one entity, a wrong one. Existing invoices
keep ``seller`` empty, which is visibly unmapped rather than confidently wrong.

Map them yourself when you know which entity each belongs to. Finalized invoices
refuse ordinary edits, so use ``django_xrechnung.sellers``, which is the supported
way to set this one link:

.. code-block:: python

   from django_xrechnung.models import SellerProfile
   from django_xrechnung.sellers import assign_seller_to_unmapped

   seller = SellerProfile.objects.get(name="Müller & Söhne GmbH")
   count = assign_seller_to_unmapped(seller)

That claims every invoice that has no seller yet. If this installation billed for
more than one entity, narrow it and check first — the application cannot tell
whether two supplier names mean the same company:

.. code-block:: python

   from django_xrechnung.models import XRechnungInvoice
   from django_xrechnung.sellers import assign_seller

   for invoice in XRechnungInvoice.objects.filter(seller__isnull=True):
       print(invoice.invoice_number, invoice.supplier_name)   # look first

   assign_seller(invoice, seller)                             # then map one

Assigning a seller is permitted on a finalized invoice because the link is not
part of the document: it records which entity issued the invoice, while every
value that reaches the XML was copied onto the invoice when the draft was made.
Nothing is re-rendered or re-validated, and the stored XML, PDF, report, hashes
and issuance time are untouched.
