Issue StartupDorf invoices
==========================

This guide records an assessment of the legacy files in
``../startupdorf/beta-vm`` and explains how to replace their invoice-generation
workflow with ``django-xrechnung``. It does not reproduce the real tax, bank,
contact, or recipient identifiers from those files. Read those values from an
approved source when configuring the deployment, and do not commit them to this
repository.

Assessment
----------

**Verdict:** the package can issue new invoices matching the saved StartupDorf
XRechnung scenario, provided it runs inside a Django host and the operational
gaps below are covered. It cannot by itself run the entire billing process.

The directory is not a Django project. It contains an uncommitted, one-off
``drafthorse`` script and one generated UBL invoice. A Django host is therefore
required before this application can provide its models, admin, permissions,
database, and document downloads. For a local proof of concept, use the bundled
:doc:`example project <example-project>`. For regular billing, install the app in
a maintained StartupDorf Django project with authentication, backups, and normal
deployment controls.

The generated invoice fits the current outbound scope:

.. list-table:: Compatibility of the saved StartupDorf invoice
   :header-rows: 1

   * - Requirement
     - Saved invoice
     - ``django-xrechnung``
   * - Syntax
     - UBL 2.1, XRechnung 3
     - Supported as XRechnung 3.0.2 UBL
   * - Parties and currency
     - German seller and buyer, EUR
     - Supported
   * - Tax
     - One standard-rated line at 19 percent
     - Supported with ``tax_category="S"`` and ``tax_rate=19``
   * - Unit and price
     - One ``C62`` unit with a net price
     - Supported
   * - Payment
     - SEPA transfer to a German IBAN
     - Supported with payment-means code 58
   * - Electronic addresses
     - Email endpoints
     - Supported with endpoint scheme ``EM``
   * - Output
     - Standalone UBL XML
     - Supported, with an additional printable PDF

Do not port the values calculated in ``zugpferd.py`` literally. The script mixes
exempt (``E``), reverse-charge (``AE``), and 19-percent tax categories and treats
gross and net amounts inconsistently. Its description also differs from the saved
XML. The saved XML instead describes an ordinary standard-rated invoice with a
net amount of EUR 3,781.51, tax of EUR 718.49, and a gross amount of EUR 4,500.00.
In this application ``unit_price`` is always the net unit price; totals and tax
are calculated by the service.

The following needs separate handling:

* The legacy script intends to embed XML in a PDF/A-3 file. This application
  produces separate XML and printable PDF files, not a ZUGFeRD/Factur-X hybrid.
* Sending the invoice to the buyer, recording delivery, accounts-receivable
  bookkeeping, payment reminders, and marking an invoice paid are outside the
  package.
* Invoice-number sequencing, customer and service catalogs, recurring billing,
  and due-date calculation belong to the host or its operating procedure. The
  package enforces uniqueness but does not allocate the next legal invoice number.
* Buyer references and electronic endpoints are recipient-provided routing data.
  KoSIT validation cannot confirm that the buyer still accepts the values from an
  old invoice.
* Seller defaults are deployment-wide. This is suitable for one StartupDorf legal
  entity, but not for choosing among multiple issuing organizations. Buyer data
  must be entered per invoice or supplied by integration code.

Set up a local billing host
---------------------------

From this repository, install the checkout and the system dependencies described
in :doc:`install`. Install the pinned KoSIT validator once into a protected
directory:

.. code-block:: console

   python -m pip install -e .
   python -m django_xrechnung.kosit /absolute/path/to/kosit
   export DJANGO_SECRET_KEY="a-stable-random-development-secret"
   export KOSIT_HOME=/absolute/path/to/kosit
   export JAVA_BIN=java
   python example/manage.py migrate
   python example/manage.py createsuperuser

The literal secret above is only a placeholder. Generate and store an actual
secret using the environment or secret-management mechanism used by the host.
The example project is for a local evaluation; do not expose its development
server publicly.

For an enduring host, follow :doc:`install` to add ``django_xrechnung`` and its
URLs to the project's settings and URL configuration. Apply migrations before
creating invoices.

Configure StartupDorf seller defaults
--------------------------------------

Add the seller and payment values to the host project's existing
``DJANGO_XRECHNUNG`` setting. For a disposable evaluation only, this can be added
to ``example/demo/settings.py``. Keep real values out of version control:

.. code-block:: python

   import os

   DJANGO_XRECHNUNG = {
       "KOSIT_HOME": os.environ["KOSIT_HOME"],
       "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
       "SELLER_DEFAULTS": {
           "supplier_name": "<registered StartupDorf name>",
           "supplier_vat_id": "<DE plus nine digits>",
           "supplier_tax_id": "<national tax number>",
           "supplier_street": "<street and number>",
           "supplier_postcode": "<five-digit postcode>",
           "supplier_city": "<city>",
           "supplier_country": "DE",
           "supplier_contact_name": "<billing contact>",
           "supplier_contact_phone": "<billing phone>",
           "supplier_contact_email": "<billing email>",
           "supplier_endpoint": "<electronic invoice email>",
           "supplier_endpoint_scheme": "EM",
           "payment_means_code": "58",
           "payment_account": "<German IBAN without spaces>",
           "payment_account_name": "<account holder>",
           "payment_terms": "Zahlbar innerhalb von 14 Tagen.",
       },
   }

Only include ``supplier_tax_id`` if it is meant to appear on the invoice. Verify
all values against current association and bank records instead of assuming that
the 2025 sample remains authoritative. See :doc:`seller-defaults` for the full
behavior of defaults.

Issue through the admin
-----------------------

Run the local server and log in as the superuser created above:

.. code-block:: console

   python example/manage.py runserver 127.0.0.1:8000

In ``http://127.0.0.1:8000/admin/``:

1. Add an XRechnung invoice. Use a new, unique invoice number; do not reuse the
   number of the already-issued sample.
2. Enter the current invoice, service, and due dates.
3. Enter the buyer's legal name, German address, email endpoint, and the exact
   buyer reference supplied for this purchase.
4. Add each invoice line. Enter net prices, ``C62`` for a unit, ``S`` for an
   ordinary taxable supply, and the applicable tax rate. Confirm the tax treatment
   with StartupDorf's accounting adviser rather than copying the legacy script.
5. Save, review the calculated net, tax, and gross totals, then choose
   **Validate and finalize selected invoices**.
6. Download and archive both XML and PDF. Send the required files through the
   channel agreed with the recipient; the package does not send them automatically.

Finalization is the issuance boundary. It validates the generated XML with KoSIT,
renders the PDF, and makes the stored invoice immutable. Correct an issued invoice
with the package's credit-note or corrected-invoice workflow instead of editing it.

Issue through Python
--------------------

The same saved-invoice scenario can be created from ``manage.py shell``. This
example deliberately uses placeholders for recipient routing data and assumes the
seller defaults above are configured:

.. code-block:: python

   from datetime import date
   from decimal import Decimal
   from pathlib import Path

   from django.contrib.auth import get_user_model
   from django.db import transaction

   from django_xrechnung.models import XRechnungLineItem
   from django_xrechnung.services import create_invoice, finalize_invoice

   owner = get_user_model().objects.get(username="<billing user>")

   with transaction.atomic():
       invoice = create_invoice(
           owner=owner,
           invoice_number="<new unique number>",
           invoice_date=date(2026, 9, 11),
           service_date=date(2026, 9, 11),
           due_date=date(2026, 9, 25),
           buyer_reference="<recipient-provided reference>",
           buyer_name="<recipient legal name>",
           buyer_street="<recipient street or department>",
           buyer_postcode="<recipient postcode>",
           buyer_city="<recipient city>",
           buyer_country="DE",
           buyer_endpoint="<recipient invoice email>",
       )
       XRechnungLineItem.objects.create(
           invoice=invoice,
           position=1,
           description="<supplied service>",
           quantity=Decimal("1.000"),
           unit_code="C62",
           unit_price=Decimal("3781.510000"),
           tax_category="S",
           tax_rate=Decimal("19.00"),
       )
       invoice = finalize_invoice(invoice)

   output = Path("startupdorf-invoices")
   output.mkdir(mode=0o700, exist_ok=True)
   (output / f"{invoice.pk}.xml").write_text(
       invoice.xml_content, encoding="utf-8"
   )
   (output / f"{invoice.pk}.pdf").write_bytes(bytes(invoice.pdf_content))

The sample net price is shown only to explain the migration from the saved XML;
replace it with the net contractual price of the new bill. Use database IDs or a
sanitized filename for exports rather than placing an unchecked invoice number in
a filesystem path.

Production readiness checklist
------------------------------

Before using this for live StartupDorf billing, confirm all of the following:

* The buyer accepts XRechnung UBL XML and a separate PDF; embedded Factur-X is not
  required.
* Current seller identity, tax treatment, buyer reference, electronic endpoint,
  payment terms, and bank account have been independently verified.
* KoSIT accepts a representative invoice and the recipient accepts a test through
  its required delivery channel.
* Staff have only the permissions described in :doc:`permissions`, and the host
  has authentication, HTTPS, database and artifact backups, monitoring, and a
  documented correction process.
* A separate process records delivery and settlement, because finalization means
  "issued and immutable", not "sent" or "paid".

With those conditions met, the package is suitable for the billing scenario found
in the assessed directory. It is not a complete billing or accounting system.
