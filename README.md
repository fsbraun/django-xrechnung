# django-xrechnung

A reusable Django app for creating XRechnung XML and printable PDF invoices.
Invoices are entered as drafts in Django admin. Finalization calculates and checks
consistency, validates UBL XML with the official local KoSIT validator, and stores
XML, PDF, and the validation report together. Downloads return the stored documents.

## Supported first release

- XRechnung 3.0.2, UBL 2.1, invoice type 380.
- German sellers and buyers, EUR, positive quantities, non-negative unit prices,
  and a positive payable amount.
- One standard-rated VAT rate per invoice: 19% or 7% (category S).
- Electronic addresses expressed as email addresses (scheme EM).
- SEPA credit transfer (code 58) to a German IBAN.
- Units C62 (unit), HUR (hour), DAY (day), and KGM (kilogram).
- Seller/buyer addresses, seller contact, buyer reference/Leitweg-ID, tax
  identifiers, actual delivery/service date, and due date or payment terms.
  A seller identifier (`supplier_identifier`) is also required when no seller
  VAT ID is supplied.
- Printable German PDF rendered by WeasyPrint with embedded fonts, wrapping descriptions, repeated table
  headers, and page numbers. This is a separate PDF document, not PDF/A or a
  ZUGFeRD/Factur-X hybrid with embedded XML.

Mixed VAT rates, exemptions, reverse charge, credit notes, corrections, discounts,
charges, attachments, and transmission integrations are subsequent scope. Unsupported
codes and scenarios are rejected on finalization. The recipient supplies the actual
buyer reference and electronic address; a reference is not inferred from the buyer name.

Requires Python 3.10+ and Django 5.2 or 6.0 (Django 6.0 requires Python 3.12+).
WeasyPrint 70 needs Pango 1.44+ and installed fonts. On Debian/Ubuntu, install
`libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core`. See the
[WeasyPrint installation guide](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html)
for other platforms. The PDF template uses DejaVu Sans with system font fallback;
all invoice values are autoescaped and external resource fetching is disabled.
Override `django_xrechnung/invoice_pdf.html` in your Django templates to customize
the layout using inline CSS and system fonts. Finalized PDFs remain unchanged.

Java 11+ is required on the application host for KoSIT; Java 21 is used in CI.

## Installation

From this checkout:

```bash
python -m pip install -e '.[test]'
```

Add `django_xrechnung` to `INSTALLED_APPS`. Use Django's authentication, sessions,
messages, and admin setup, including authentication and CSRF middleware. Include
its URLs:

```python
from django.urls import include, path

urlpatterns = [
    path("xrechnung/", include("django_xrechnung.urls")),
]
```

Run the supplied migrations:

```bash
python manage.py migrate
```

Install the pinned validator into a new directory writable by your deployment
user. Installation downloads public tooling only; invoice validation runs locally.

```bash
python -m django_xrechnung.kosit /path/to/kosit
```

This installs **KoSIT 1.6.3** and the **XRechnung 3.0.2 rule bundle dated
2026-08-31**, verifies their SHA-256 checksums, and records an installation manifest.
Existing directories are not overwritten. Runtime validation checks the manifest
and fails if installed files have changed. Deploy the installation read-only to
the application user.

Configure Django:

```python
DJANGO_XRECHNUNG = {
    "KOSIT_HOME": "/path/to/kosit",
    "JAVA_BIN": "java",  # Or an absolute path to Java.
    "VALIDATOR_TIMEOUT": 60,
    "PAGINATION_SIZE": 20,
}
```

Alternatively, set the same keys under `[tool.django-xrechnung]` in
`BASE_DIR / "pyproject.toml"`. Django settings take precedence and are read at
runtime. Old options such as `XML_VALIDATION`, `CURRENCY`, and `DEFAULT_TAX_RATE`
are rejected: validation is mandatory, and supported invoice values live on the
models.

## Admin workflow and permissions

1. Grant staff users the standard view/add/change/delete permissions for invoices
   and line items as appropriate, plus `finalize_xrechnunginvoice` when authorized
   to issue invoices.
2. Create an invoice in admin, fill its party/reference/payment details, and add
   lines inline. Totals are calculated automatically when lines are saved or deleted.
3. Follow **Review and finalize invoice**, then submit **Validate and finalize**.
   The admin list also offers **Validate and finalize selected invoices**.
4. Download XML and PDF from the detail page or admin. Missing fields and failed
   business rules leave the invoice as a draft and display errors. An unavailable
   validator also leaves the invoice as a draft.

Every web, JSON, XML, and PDF view requires invoice view permission. Ordinary users
can access only invoices they own. New admin invoices belong to their creator.
`manage_all_invoices` permits access across owners (including unassigned invoices),
while normal model permissions still control available operations. Superusers have
these permissions automatically. This is an ownership model, not organization-level
multi-tenancy. HTML pages use your configured `LOGIN_URL`.

Finalizing requires both change and finalize permissions and a CSRF-protected POST.
GET downloads never finalize or change data. Draft downloads return HTTP 409;
inaccessible invoice IDs return 404. JSON endpoints return 401 for anonymous users
and 403 for users without the necessary model permission.

## Python usage

Example values below are fictional and must be replaced with actual invoice data.

```python
from datetime import date
from decimal import Decimal
from django_xrechnung.models import XRechnungInvoice, XRechnungLineItem
from django_xrechnung.services import finalize_invoice

invoice = XRechnungInvoice.objects.create(
    owner=user,
    invoice_number="INV-2026-001",
    invoice_date=date(2026, 9, 9),
    service_date=date(2026, 9, 9),
    due_date=date(2026, 10, 9),
    buyer_reference="04011000-12345-03",
    supplier_name="Müller & Söhne GmbH",
    supplier_vat_id="DE123456789",
    supplier_street="Musterstraße 1",
    supplier_postcode="10115",
    supplier_city="Berlin",
    supplier_contact_name="Erika Müller",
    supplier_contact_phone="+49 30 1234567",
    supplier_contact_email="rechnung@example.org",
    supplier_endpoint="rechnung@example.org",
    buyer_name="Beispielverwaltung",
    buyer_street="Rathausstraße 2",
    buyer_postcode="28195",
    buyer_city="Bremen",
    buyer_endpoint="eingang@example.org",
    payment_account="DE89370400440532013000",
    payment_account_name="Müller & Söhne GmbH",
)
XRechnungLineItem.objects.create(
    invoice=invoice,
    position=1,
    description="Beratung & Prüfung",
    quantity=Decimal("2.000"),
    unit_code="HUR",
    unit_price=Decimal("50.000000"),
    tax_rate=Decimal("19.00"),
)

invoice = finalize_invoice(invoice)
# invoice.xml_content: validated UTF-8 XML as text
# bytes(invoice.pdf_content): printable PDF
# invoice.validation_report: official KoSIT report
# invoice.total_amount: Decimal('119.00')
```

Save changes before calling `finalize_invoice()`: it loads the persisted invoice
and lines under a transaction lock. Python callers are trusted integrations and
must enforce their own authorization; the supplied admin and views do so.

Money uses `Decimal` with half-up rounding: round each quantity × price to cents,
sum line net amounts by VAT category/rate, then round the group's VAT to cents.
The payable amount is net plus VAT; unit prices retain up to six decimals and
quantities three. Do not supply manual invoice or line totals. Reload the invoice
after line changes to observe updated totals on an existing Python instance.

Finalized invoices and their lines cannot be edited or deleted through the supported
model/admin API. Repeated finalization returns the same XML and PDF bytes. Bulk
create/update methods are disabled because they bypass these safeguards. Direct SQL,
private Django managers, and database administrator writes are outside this API.

## Endpoints

| Method | Path under `/xrechnung/` | Result |
| --- | --- | --- |
| GET | `/` | Invoice list |
| GET | `invoice/{id}/` | Review and document downloads |
| POST | `invoice/{id}/finalize/` | Validate and finalize; redirect on success |
| GET | `api/invoices/` | JSON list |
| GET | `api/invoices/{id}/` | JSON detail |
| GET | `api/invoices/{id}/xml/` | Finalized XML |
| GET | `api/invoices/{id}/pdf/` | Finalized PDF |

There is no JSON creation/editing API in this milestone.

## Upgrading existing data

The new migration preserves existing records and stored XML, marking all invoices
as drafts with no owner. Assign owners using an account with `manage_all_invoices`,
fill the new required fields, and save each line to recalculate its amount. Saving
the invoice recalculates its totals. Historical manually entered totals are not
silently rewritten by the migration. Existing XML is never treated as validated
or returned by the download endpoints until the invoice is finalized again.

`supplier_tax_id` is a national tax registration number. Move VAT IDs previously
stored there to `supplier_vat_id`; use `buyer_vat_id` for buyer VAT identification.
The legacy `buyer_tax_id` is retained for migration compatibility and is not mapped
to a VAT identifier in XML.

## Development and validation

```bash
python -m pytest
```

Official integration tests are skipped unless `KOSIT_HOME` is set. CI makes them
mandatory:

```bash
KOSIT_HOME=/path/to/kosit JAVA_BIN=java python -m pytest --require-kosit
python -m django check --settings=tests.settings
python -m django makemigrations --check --dry-run --settings=tests.settings
ruff check django_xrechnung tests
python -m build
```

Tests cover rounding, edits/deletions, unsupported fields, ownership and CSRF,
immutable artifacts, failure rollback, XML escaping, German PDF text, multiple
pages, migration from existing records, and real KoSIT acceptance/rejection. The
representative generated XML is in `tests/fixtures/valid_invoice.xml`.

To validate that fixture directly with the installed tool:

```bash
java -jar /path/to/kosit/validator-1.6.3-standalone.jar \
  -s /path/to/kosit/scenarios.xml -r /path/to/kosit \
  -o /tmp tests/fixtures/valid_invoice.xml
```

The package includes migrations and templates. CI also builds a wheel, installs it
in a fresh environment outside the checkout, migrates an empty database, and
creates/downloads validated XML and PDF through the installed app.

## References and license

- [XRechnung specification and releases](https://xeinkauf.de/xrechnung/versionen-und-bundles/)
- [KoSIT validator 1.6.3](https://github.com/itplr-kosit/validator/releases/tag/v1.6.3)
- [Pinned XRechnung rules](https://github.com/itplr-kosit/validator-configuration-xrechnung/releases/tag/v2026-08-31)

This project uses the BSD 3-Clause License; see [LICENSE](LICENSE). The downloaded
KoSIT distribution, WeasyPrint, and system fonts retain their upstream licenses.
