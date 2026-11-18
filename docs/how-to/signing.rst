Sign issued invoices
====================

German law does not require an e-invoice to be signed, and XRechnung defines no
signature. Sign when an archive, a customer or another jurisdiction asks for one.
Signing is off until you configure it.

What you get
------------

A **detached XAdES-BES signature**: a separate XML document that names the invoice
XML and holds its digest, the signing certificate and the signing time. The
invoice XML is not changed. It is still exactly the document the validator
accepted, and ``xml_sha256`` still describes it. CII is signed the same way as UBL,
which matters because CII's schema has no place for an embedded signature.

The signature refers to the XML as ``invoice_<pk>.xml``, the name the XML is
downloaded under. Deliver the two together, under those names:

* ``/api/invoices/<pk>/xml/`` returns ``invoice_<pk>.xml``
* ``/api/invoices/<pk>/signature/`` returns ``invoice_<pk>.signature.xml``

The signature request answers ``404`` for an invoice issued unsigned.

Configure a key
---------------

Install the extra:

.. code-block:: console

   pip install 'django-xrechnung[signing]'

Point ``SIGNING`` at a PKCS#12 (``.p12``/``.pfx``) file holding the key and its
certificate chain:

.. code-block:: python

   DJANGO_XRECHNUNG = {
       "SIGNING": {
           "BACKEND": "django_xrechnung.signing.PKCS12Signer",
           "OPTIONS": {
               "PATH": "/etc/xrechnung/signer.p12",
               # Read from the environment, so it is not in your settings file.
               "PASSWORD_ENV": "XRECHNUNG_SIGNING_PASSWORD",
           },
       },
   }

``OPTIONS`` are passed to the backend as keyword arguments. ``PKCS12Signer``
takes ``PATH``, and either ``PASSWORD_ENV`` or ``PASSWORD``. RSA and EC keys are
supported.

``manage.py check`` loads the key at startup and reports a missing package, an
unreadable file, a wrong password, a key that does not belong to its certificate,
or a certificate that is not valid now, as ``django_xrechnung.E009``.
``manage.py xrechnung_doctor`` goes further. It signs and verifies a throwaway
document, and warns 30 days before the certificate expires.

What happens at issuance
------------------------

The signer is loaded before anything is rendered. The signature is made last,
over the exact bytes that were validated, and is verified once before it is
stored. All of this happens inside the issuing transaction, so a signing failure
leaves the invoice a draft and spends no number, like any other failure.

The signature is stored as an artifact next to the XML and PDF, under
``ARTIFACTS["PATTERN"]`` with kind ``signature``. Its hash is in
``signature_sha256``. ``evidence["signature"]`` records the format, the reference,
the certificate's SHA-256 fingerprint, subject, issuer, serial and expiry, the
signing time, and the signxml version. Like every other issued artifact, the
signature cannot be changed afterwards. ``retention.retire()`` removes it together
with the documents.

.. note::

   The signer is called while the invoice-number counter is locked. That is free
   with a local key. A remote signing service or an HSM holds the lock for as long
   as the call takes, so concurrent issuances in the same series wait for it.

Check a stored signature
------------------------

.. code-block:: python

   from django_xrechnung.signing import SignatureError, verify_invoice

   try:
       verify_invoice(invoice)
   except SignatureError as exc:
       ...

This confirms that the stored signature is the one issued and that it still
matches the stored XML. It also confirms that the certificate inside the signature
is the one recorded at issuance. It does **not** decide whether that certificate
should be trusted. That depends on your PKI, and needs a full validator, for
example the EU DSS demonstration or your trust service provider's.

Keep the key elsewhere
----------------------

To use an HSM or a remote signing service, subclass
``django_xrechnung.signing.Signer`` and name your class as ``BACKEND``:

.. code-block:: python

   from django_xrechnung.signing import Signer

   class HsmSigner(Signer):
       def __init__(self, SLOT, LABEL):
           self._key = load_hsm_key(SLOT, LABEL)   # a cryptography key object
           self._chain = load_chain(SLOT, LABEL)   # [leaf, *intermediates]

       def key(self):
           return self._key

       def certificates(self):
           return self._chain

``key()`` must return a ``cryptography`` RSA or EC private key, or any object with
the same interface whose ``sign()`` passes the work on to the HSM.
``certificates()`` returns the signing certificate first.

Not yet supported
-----------------

* Timestamps (XAdES-T). The signing time is the signer's own clock.
* ASiC-E containers that bundle the XML and the signature in one file.
* PAdES signatures on the PDF, including Factur-X.
* Signatures embedded in UBL (``ext:UBLExtensions``).
* Verifying signatures on received documents.
