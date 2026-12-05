# django-xrechnung

[![PyPI version](https://badge.fury.io/py/django-xrechnung.svg)](https://pypi.org/project/django-xrechnung/)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/django-xrechnung)](https://pypi.org/project/django-xrechnung/)
[![PyPI - Django Versions from Framework Classifiers](https://img.shields.io/pypi/frameworkversions/django/django-xrechnung)](https://www.djangoproject.com/)
[![PyPI - License](https://img.shields.io/pypi/l/django-xrechnung)](https://codeberg.org/fsbraun/django-xrechnung/src/branch/main/LICENSE)
[![Documentation Status](https://readthedocs.org/projects/django-xrechnung/badge/?version=stable)](https://django-xrechnung.readthedocs.io/en/stable/)
[![Latest on Django Packages](https://img.shields.io/badge/Django%20Packages-django--xrechnung-8c3c26)](https://djangopackages.org/packages/p/django-xrechnung/)

**Need XRechnung, Factur-X or Peppol invoices inside an existing Django project?
Install this instead of implementing EN 16931 yourself.**

You pass in buyer and line items. You get back an XRechnung, Factur-X or Peppol
BIS XML file that has passed the official validation rules, and a matching PDF in
the buyer's language, both stored on the invoice. Everything runs on your own
server.

```bash
pip install django-xrechnung
```

See it in production: [belegprobe.de](https://belegprobe.de) runs on django-xrechnung.

## From your order to a valid e-invoice

```python
from datetime import date
from decimal import Decimal

from django_xrechnung.line_sources import SourceLine, materialize_lines
from django_xrechnung.services import create_draft, finalize_invoice

invoice = create_draft({               # seller, bank account and terms come from settings
    "invoice_number": "RE-2026-0142",
    "invoice_date": date.today(),
    "service_date": date.today(),
    "buyer_name": "Beispielverwaltung",
    "buyer_street": "Rathausstraße 2", "buyer_postcode": "28195", "buyer_city": "Bremen",
    "buyer_endpoint": "eingang@example.org",
    "buyer_reference": "04011000-12345-03",   # Leitweg-ID
})
materialize_lines(invoice, [
    SourceLine(description="Beratung", quantity=Decimal("2"), unit_code="HUR", unit_price=Decimal("50")),
    SourceLine(description="Fachbuch", unit_price=Decimal("100"), tax_rate=Decimal("7")),
], source_type="shop.Order")

invoice = finalize_invoice(invoice)    # validate with KoSIT, render XML + PDF, lock the invoice
invoice.xml, invoice.pdf               # stored files, ready to send or download
```

For Factur-X, add `"output_format": "facturx_cii"` to the `create_draft` values. Use
`"facturx_hybrid"` for a PDF/A-3 file with the XML embedded, and `"peppol_ubl"`
for Peppol BIS Billing 3.0. `"document_locale": "fr"` writes the PDF in French.

## What comes out

This is the actual output of the code above. Files:
[`invoice.pdf`](https://codeberg.org/fsbraun/django-xrechnung/raw/branch/main/docs/_static/sample/invoice.pdf),
[`xrechnung-ubl.xml`](https://codeberg.org/fsbraun/django-xrechnung/src/branch/main/docs/_static/sample/xrechnung-ubl.xml),
[`facturx-cii.xml`](https://codeberg.org/fsbraun/django-xrechnung/src/branch/main/docs/_static/sample/facturx-cii.xml).

<table>
<tr>
<th>PDF</th>
<th>XRechnung XML (excerpt)</th>
</tr>
<tr>
<td valign="top" width="45%">
<img src="https://codeberg.org/fsbraun/django-xrechnung/raw/branch/main/docs/_static/sample/invoice.png" alt="Generated PDF invoice RE-2026-0142 with two VAT rates" width="380">
</td>
<td valign="top">

```xml
<Invoice ...>
  <cbc:CustomizationID>
    urn:cen.eu:en16931:2017#compliant
    #urn:xeinkauf.de:kosit:xrechnung_3.0
  </cbc:CustomizationID>
  <cbc:ID>RE-2026-0142</cbc:ID>
  <cbc:BuyerReference>
    04011000-12345-03
  </cbc:BuyerReference>
  <!-- seller, buyer, SEPA, terms … -->
  <cac:TaxTotal>
    <cbc:TaxAmount>26.00</cbc:TaxAmount>
    <cac:TaxSubtotal>
      <cbc:TaxableAmount>100.00</cbc:TaxableAmount>
      <cbc:TaxAmount>7.00</cbc:TaxAmount>
      <cac:TaxCategory>
        <cbc:ID>S</cbc:ID>
        <cbc:Percent>7.00</cbc:Percent>
      </cac:TaxCategory>
    </cac:TaxSubtotal>
    <!-- 19 % subtotal … -->
  </cac:TaxTotal>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount>200.00</cbc:TaxExclusiveAmount>
    <cbc:PayableAmount>226.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <!-- two InvoiceLine elements … -->
</Invoice>
```

</td>
</tr>
</table>

## Why not build it yourself?

The XML is the easy part. These are the parts that take the time:

- **Validation you can trust.** Every invoice goes through the official
  [KoSIT validator](https://github.com/itplr-kosit/validator) with pinned
  XRechnung 3.0.2 and Peppol BIS 3.0.21 rules before it is issued. If it is rejected, nothing is stored
  and no invoice number is used up. Without Java, the same pinned rules run on
  SaxonC-HE instead.
- **VAT arithmetic that matches the rules.** Mixed rates, exemptions, reverse charge,
  intra-community supply and export, line discounts and surcharges, prepaid and
  rounding amounts, and early-payment discounts (Skonto). Totals are calculated
  with correct decimal rounding.
- **Invoices across Europe.** Sellers and buyers in any country, VAT IDs, postcodes
  and IBANs checked against their own country's format, VAT rates by country and
  date, the EU place-of-supply rules as category suggestions, VATEX codes and
  notices, a separate VAT accounting currency, and an opt-in VIES check.
- **A PDF the buyer can read.** German, English, French, Dutch, Italian, Spanish
  or Polish, with numbers, dates and addresses written the way the language and
  the country write them.
- **Immutable issued documents.** Finalized invoices cannot be edited. XML, PDF,
  validation report and SHA-256 hashes are stored together. Corrections and credit
  notes refer back to the original invoice.
- **Gap-free numbering.** Number series per seller are allocated inside the
  issuing transaction.
- **Optional XML signing.** Detached XAdES-BES signatures with a PKCS#12 key or
  a custom signing backend, stored alongside the issued documents. The validated
  XML stays unchanged.
- **All the formats.** XRechnung UBL, XRechnung CII, Factur-X EN 16931,
  Factur-X (ZUGFeRD) PDF/A-3b hybrids, issued without Java and optionally
  checked with veraPDF, and Peppol BIS Billing 3.0.
- **Incoming invoices too.** Receive XRechnung, Factur-X or Peppol files, validate
  them safely, and review the parsed data in the admin.
- **Django-native.** Admin screens, permissions, multiple sellers, JSON endpoints,
  signals before and after issuing, customizable PDF templates, and pluggable storage.

## Get started

```bash
pip install django-xrechnung              # add [cii], [hybrid] or [inbound] as needed
python -m django_xrechnung.kosit /opt/kosit   # one-time download of the pinned validator
```

```python
INSTALLED_APPS += ["django_xrechnung"]
DJANGO_XRECHNUNG = {
    "KOSIT_HOME": "/opt/kosit",
    "SELLER_DEFAULTS": {"supplier_name": "Example GmbH", ...},
}
```

The KoSIT validator needs Java. To validate without it, install
`django-xrechnung[validator]` and add `--rules-only` to the second command: the
same rules then run on SaxonC-HE. PDF rendering uses
[WeasyPrint](https://weasyprint.org/). The
**[first-invoice tutorial](https://django-xrechnung.readthedocs.io/en/stable/tutorials/first-invoice.html)**
takes you from installation to your first downloaded XML and PDF. The
[installation guide](https://django-xrechnung.readthedocs.io/en/stable/how-to/install.html)
lists the system packages you need.

## Sign issued XML

Install `django-xrechnung[signing]` and add a signer to `DJANGO_XRECHNUNG`:

```python
DJANGO_XRECHNUNG["SIGNING"] = {
    "BACKEND": "django_xrechnung.signing.PKCS12Signer",
    "OPTIONS": {
        "PATH": "/etc/xrechnung/signer.p12",
        "PASSWORD_ENV": "XRECHNUNG_SIGNING_PASSWORD",
    },
}
```

Set the named environment variable to the key's password. Finalizing an invoice
then creates a separate signature over its XML, available as `invoice.signature`
and through `/api/invoices/<pk>/signature/`. A signing failure rolls back issuing,
including number allocation. Signing works with UBL and CII; it is disabled by
default. See the [signing guide](https://django-xrechnung.readthedocs.io/en/stable/how-to/signing.html)
for custom backends and verification.

## Scope

**Beta (0.7.0)**, tested against real KoSIT acceptance and rejection.
Sellers and buyers can be in any country. Invoices are in EUR or another European
currency, or in a currency such as USD when the seller's VAT accounting currency
is stated beside it. Electronic addresses can use any scheme of the official
list, and any UN/ECE unit code works. Payment can be by SEPA credit transfer, SEPA direct debit, or card.
Peppol BIS Billing 3.0 is issued and received; sending it goes through an access
point provider the host connects. National formats beyond XRechnung and Peppol,
such as France's 2026 rules or Italy's FatturaPA, document-level allowances and
charges, and sending by e-mail are not supported yet. The
[supported invoice scenarios](https://django-xrechnung.readthedocs.io/en/stable/reference/supported-invoices.html)
list the exact limits.

## Documentation

**[django-xrechnung.readthedocs.io](https://django-xrechnung.readthedocs.io/en/stable/)**

- [Fill invoices from your own models](https://django-xrechnung.readthedocs.io/en/stable/how-to/line-sources.html)
- [Choose CII or Factur-X output](https://django-xrechnung.readthedocs.io/en/stable/how-to/output-formats.html)
- [Invoice across borders](https://django-xrechnung.readthedocs.io/en/stable/how-to/cross-border.html)
- [Invoice through Peppol](https://django-xrechnung.readthedocs.io/en/stable/how-to/peppol.html)
- [VAT exemptions and reverse charge](https://django-xrechnung.readthedocs.io/en/stable/how-to/vat-categories.html)
- [PDF languages and your own template](https://django-xrechnung.readthedocs.io/en/stable/how-to/customize-pdf.html)
- [Credit notes and corrections](https://django-xrechnung.readthedocs.io/en/stable/how-to/adjustments.html)
- [Automatic numbering](https://django-xrechnung.readthedocs.io/en/stable/how-to/numbering.html)
- [Early-payment discounts (Skonto)](https://django-xrechnung.readthedocs.io/en/stable/how-to/cash-discounts.html)
- [Sign issued XML](https://django-xrechnung.readthedocs.io/en/stable/how-to/signing.html)
- [Receive and review incoming invoices](https://django-xrechnung.readthedocs.io/en/stable/how-to/receive-documents.html)
- [Python API](https://django-xrechnung.readthedocs.io/en/stable/reference/python-api.html) ·
  [HTTP API](https://django-xrechnung.readthedocs.io/en/stable/reference/http-api.html) ·
  [Configuration](https://django-xrechnung.readthedocs.io/en/stable/reference/configuration.html)

There is also a [runnable example project](https://codeberg.org/fsbraun/django-xrechnung/src/branch/main/example/README.md),
along with the [changelog](https://codeberg.org/fsbraun/django-xrechnung/src/branch/main/CHANGELOG.md)
and the [contributing guide](https://codeberg.org/fsbraun/django-xrechnung/src/branch/main/CONTRIBUTING.md).

## License

[BSD 3-Clause](https://codeberg.org/fsbraun/django-xrechnung/src/branch/main/LICENSE).
KoSIT, WeasyPrint and the system fonts keep their own upstream licenses.
