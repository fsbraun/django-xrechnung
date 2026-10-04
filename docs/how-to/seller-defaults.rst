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

Where the defaults come from
----------------------------

One rule applies however a draft is created: in Python with
:func:`django_xrechnung.services.create_draft`, through the JSON API, or in the
admin. A draft that names a seller starts from that seller's profile (see
:doc:`multiple-sellers`); a draft without a seller starts from
``SELLER_DEFAULTS``. The two are not mixed. Explicitly supplied values,
including empty strings, override the defaults, and the defaults are copied once:
editing a profile or the setting later never changes an existing draft.

The admin applies the rule when it opens the form. If the user may issue for
exactly one seller, the form is prefilled from that seller; otherwise from
``SELLER_DEFAULTS``, because the seller is only chosen afterwards and choosing it
does not refill the form.

Direct ``XRechnungInvoice.objects.create()`` applies no defaults.
``services.create_invoice()`` is deprecated and will be removed in 0.6: it uses
``SELLER_DEFAULTS`` even for a draft with a seller, and does not validate.

See :doc:`../reference/configuration` for accepted keys and TOML precedence.
