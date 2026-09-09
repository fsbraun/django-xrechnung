Reuse seller and payment details
================================

Add ``SELLER_DEFAULTS`` to your existing ``DJANGO_XRECHNUNG`` settings dictionary:

.. code-block:: python

   DJANGO_XRECHNUNG["SELLER_DEFAULTS"] = {
       "supplier_name": "Example GmbH",
       "supplier_vat_id": "DE123456789",
       "supplier_street": "Musterstraße 1",
       "supplier_postcode": "10115",
       "supplier_city": "Berlin",
       "supplier_contact_name": "Erika Müller",
       "supplier_contact_phone": "+49 30 1234567",
       "supplier_contact_email": "rechnung@example.org",
       "supplier_endpoint": "rechnung@example.org",
       "payment_account": "DE89370400440532013000",
       "payment_account_name": "Example GmbH",
       "payment_terms": "Zahlbar innerhalb von 30 Tagen.",
   }

Replace these fictional values with your seller's details. New admin invoice
forms now prefill these fields. Users can change or clear them before saving.
Existing invoices retain their own values when settings change.

In a Python integration use :func:`django_xrechnung.services.create_invoice`.
Pass invoice-specific fields as keyword arguments; explicitly supplied values,
including empty strings, override configured defaults. Direct
``XRechnungInvoice.objects.create()`` does not apply seller defaults.

Defaults are shared across the deployment, not chosen per user or organization.
See :doc:`../reference/configuration` for accepted keys and TOML precedence.
