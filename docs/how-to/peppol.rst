Invoice through Peppol
======================

Peppol is the network most European public buyers, and many companies, receive
e-invoices through. Its invoice format is Peppol BIS Billing 3.0: UBL with
OpenPeppol's rules on top of EN 16931. The app issues it like any other format.
Sending it is a separate step, through an access point provider of your choice.

Issue a Peppol invoice
----------------------

Choose **Peppol BIS Billing 3.0 (UBL) + printable PDF** as the output format in
the admin, or in Python:

.. code-block:: python

   invoice.output_format = "peppol_ubl"
   invoice.save()

Peppol needs a few things XRechnung does not, and leaves out some it does. While
you edit the draft, the app checks:

- **Both electronic addresses**, in a scheme Peppol routes by. Peppol delivers to a
  registered participant, never to an email address, so ``EM`` is refused. Ask
  the buyer which identifier they are registered under: a German authority
  usually has its Leitweg-ID (``0204``), a company often its VAT ID (``9930`` in
  Germany, ``9944`` in the Netherlands, …), a GLN (``0088``) or a national company
  number (``0106`` KvK, ``0192`` in Norway, ``0208`` in Belgium, ``0007`` in Sweden).
- **A buyer reference or a purchase order number.** One of the two is enough.
- **Peppol's German rules** when seller and buyer are both in Germany. They ask for
  what XRechnung asks for: the seller's contact, both cities and postcodes, the
  buyer reference, and no lines not subject to VAT (O).
- **A corrected invoice (384)** only between German parties. Elsewhere, issue a
  credit note and a new invoice.
- **A percentage with every base amount** on a line allowance or charge.

On issue, the official Peppol rules validate the invoice, as the XRechnung rules
do for XRechnung. They include national rules this app does not check itself,
such as the check digits of a Norwegian organisation number, and they have the
last word. The validation evidence names the rules as ``Peppol BIS Billing 3.0.21``.

Install the Peppol rules
------------------------

``python -m django_xrechnung.kosit`` installs KoSIT's configuration for Peppol BIS
Billing 3.0 into ``peppol/`` inside the installation, with OpenPeppol's rules.
Both backends use it, so Peppol invoices validate without Java too.

An installation made before Peppol support was added has no Peppol rules. It
still issues XRechnung and Factur-X; a Peppol invoice gets an error telling you
to install a new one. ``manage.py xrechnung_doctor`` shows which you have.
Install the new one into a new directory and point ``KOSIT_HOME`` at it; the
installer never changes an existing one.

The pinned rules are the "May 2026" release, 3.0.21, which applies from
17 August 2026. OpenPeppol publishes a release every May and November, and a
release applies from a fixed date some months later. A new release of this app
moves the pin.

Send it
-------

The app does not send invoices. Peppol delivers through *access points*:
certified services that look the receiver up in the Peppol directory and send
over AS4. Running one takes a certification of its own, so you contract an
access point provider and use their API.

What every provider needs is the same handful of values.
:func:`django_xrechnung.peppol.envelope` takes them from an issued invoice:

.. code-block:: python

   from django_xrechnung.peppol import envelope

   letter = envelope(invoice)
   letter.sender          # "9930:DE123456789"
   letter.receiver        # "0204:991-33333TEST-33"
   letter.receiver_id     # "iso6523-actorid-upis::0204:991-33333TEST-33"
   letter.document_type   # the Peppol document type identifier
   letter.process         # "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"
   letter.document        # the issued XML, byte for byte as validated

``envelope`` refuses a draft, an invoice issued in another format, and a stored
file that no longer matches the hash recorded at issue.

Connect your provider by writing a class with two methods, and name it in the
settings:

.. code-block:: python

   # myproject/peppol.py
   import requests

   class ProviderTransport:
       def send(self, envelope):
           response = requests.post(
               "https://api.example-provider.eu/v1/documents",
               params={"receiver": envelope.receiver_id},
               data=envelope.document,
               headers={"Content-Type": "application/xml"},
               timeout=30,
           )
           response.raise_for_status()
           return response.json()["id"]

       def status(self, transmission_id):
           response = requests.get(
               f"https://api.example-provider.eu/v1/documents/{transmission_id}",
               timeout=30,
           )
           response.raise_for_status()
           return response.json()["status"]

.. code-block:: python

   DJANGO_XRECHNUNG = {
       # ...
       "PEPPOL_TRANSPORT": "myproject.peppol.ProviderTransport",
   }

``send`` returns the provider's identifier for the transmission and raises when
the provider did not take the document. ``status`` returns the provider's answer
as text; providers word it differently, so the app does not interpret it.
:func:`~django_xrechnung.peppol.get_transport` returns an instance of the
configured class.

Send from a worker, not from the hook. ``invoice_finalized`` runs after the
commit, in the process that committed, and is lost if that process dies, so
record in it that there is something to send, and let a worker that can retry do
the sending:

.. code-block:: python

   from django.dispatch import receiver

   from django_xrechnung.hooks import invoice_finalized
   from django_xrechnung.peppol import envelope, get_transport


   @receiver(invoice_finalized)
   def queue_for_peppol(sender, invoice, **kwargs):
       if invoice.xml_profile == "peppol_bis_3":
           Outbox.objects.create(invoice=invoice)  # a model of your own


   def send_pending():  # run by your task queue
       transport = get_transport()
       for row in Outbox.objects.filter(transmission_id=""):
           row.transmission_id = transport.send(envelope(row.invoice))
           row.save(update_fields=["transmission_id"])

Receive Peppol invoices
-----------------------

A Peppol invoice your access point hands you is received like any other document
(see :doc:`receive-documents`). It is recognised by its specification identifier
and validated against the same pinned Peppol rules.
