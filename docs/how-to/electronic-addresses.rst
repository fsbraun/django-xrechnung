Address the recipient: Leitweg-ID, VAT ID or GLN
=================================================

Every XRechnung names an electronic address for the seller (BT-34) and the buyer
(BT-49). It is how the recipient's system routes the document, so use the address
the recipient gave you, not one you looked up. Email is the default. Public-sector
recipients usually give a Leitweg-ID instead.

A Peppol invoice cannot use email: Peppol delivers to registered participants
only, so both addresses need a scheme Peppol routes by. See :doc:`peppol`.

Supported schemes
-----------------

.. list-table::
   :header-rows: 1

   * - Scheme
     - Code
     - Checked before saving
   * - Email
     - ``EM``
     - A valid email address
   * - Leitweg-ID
     - ``0204``
     - Format and the ISO/IEC 7064 MOD 97-10 check digits, as in ``991-33333TEST-33``
   * - GLN (Global Location Number)
     - ``0088``
     - Thirteen digits with the GS1 check digit
   * - VAT ID of a country
     - ``9910`` to ``9957``, such as ``9930`` (Germany) or ``9957`` (France)
     - A VAT ID of the scheme's own country, prefix included, as in ``DE123456789``
   * - Belgian enterprise number
     - ``0208``
     - Ten digits with the MOD 97 check digits
   * - SIREN, SIRET (France); organisation numbers (Sweden, Norway); KvK, OIN (Netherlands)
     - ``0002``, ``0009``, ``0007``, ``0192``, ``0106``, ``0190``
     - The register's number of digits
   * - IBAN
     - ``9918``
     - Check digits and the country's IBAN length
   * - Any other scheme on the list
     - for example ``0060`` (D-U-N-S)
     - No spaces

In the admin, pick the scheme next to each address. In Python, set both fields:

.. code-block:: python

   invoice.buyer_endpoint_scheme = "0204"
   invoice.buyer_endpoint = "991-33333TEST-33"   # Replace with the recipient's Leitweg-ID.
   invoice.save()

``invoice.full_clean()`` reports an address that does not fit its scheme, and
finalization refuses it. A draft may leave the address empty until it is known;
finalization requires it. The same check applies to seller profiles and to
``supplier_endpoint`` in ``SELLER_DEFAULTS``.

The buyer reference is a separate field
---------------------------------------

The Leitweg-ID often appears twice: as the buyer's electronic address and as the
buyer reference (BT-10, ``buyer_reference``). XRechnung requires the buyer
reference and both electronic addresses on every invoice; Factur-X does not.
The electronic address is how the document is delivered. Fill both when the recipient asks for it.

What the check does not prove
-----------------------------

A correct check digit means the address is well formed, not that it exists or that
the recipient receives invoices there. The validator only checks that the scheme is
on the official list (BR-CL-25). Sending the invoice is outside this application.

The rules list about a hundred schemes, and the app accepts all of them. The ones
named above get a format check of their own; for the rest, make sure you copy the
address exactly as the recipient gave it.
