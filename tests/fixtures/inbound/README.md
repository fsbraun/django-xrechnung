# Receipt corpus

`manifest.json` records the exact SHA-256, provenance, license notice, profile
and expected validation outcome for every case. Tests check both the checksums
and results using the real pinned validators. These PDFs are extraction fixtures;
they do not claim PDF/A conformance.

The six original CII samples come from pretix/python-drafthorse commit
`cca3b5e2552b394e156df4e078089e9793568033`, `tests/samples/zugferd_2p3_*.xml`.
Their embedded FeRD usage notices are preserved verbatim. The upstream repository
license is included as `DRAFTHORSE-LICENSE.txt` (Apache-2.0); the embedded sample
notices also apply. The manifest records the original download URLs.

Project-generated derivatives:

- `xrechnung-cii-valid.xml`: `xrechnung-cii.xml` with the seller contact's
  `DepartmentName` removed. The original has both PersonName and DepartmentName
  and is rejected by the pinned XRechnung rules (CII-SR-465); it remains unchanged
  as a negative fixture.
- `rejected-cii.xml`: EN 16931 sample with DuePayableAmount changed to `1.00`.
  The original usage notice is reproduced in `FERD-NOTICE.txt`, because XML
  reserialization omits the comments preceding the document element.
- `unsupported-profile.xml`: EN 16931 sample with an unknown guideline ID.
- `ubl.xml`: copy of the project's `../valid_invoice.xml`.
- `ubl-credit.xml`: change that UBL root/namespace to CreditNote, type to 381,
  InvoiceLine to CreditNoteLine, and InvoicedQuantity to CreditedQuantity.
  Move DueDate into PaymentMeans as PaymentDueDate, as required by CreditNote.
- `malformed.xml`, `unknown.xml`, `malformed.pdf`: intentionally invalid or
  unrecognized minimal files.
- PDFs: one blank 72-by-72 page, created by pypdf 6.18.0. `hybrid.pdf` embeds
  `en16931.xml` as `factur-x.xml`; `misnamed.pdf` embeds those same bytes as
  `../../invoice.bin`. `multiple.pdf` embeds `en16931.xml` and `basic.xml` as
  `factur-x.xml` and `other.xml`. `no-xml.pdf` has no attachments;
  `malformed-embedded.pdf` embeds `malformed.xml` as `factur-x.xml`.

Dependency evaluation (2026-09-10): drafthorse 2025.2.0 reads the supported CII
fixtures with `Document.parse(..., strict=False)` and preserves invoice ID and
guideline ID. This proves a candidate for 6C; it does not import invoice fields
or establish validation acceptance. It is a test dependency for now.

Both pypdf and factur-x were evaluated on the PDF cases. factur-x 6.8's extraction
helper finds `hybrid.pdf`, misses `misnamed.pdf`, and selects `factur-x.xml` from
`multiple.pdf`. Its defaults check XSD but not Schematron. We therefore use pypdf
6.18.0 to enumerate bounded attachment candidates, including duplicates and catalog
associated files, and make ambiguity explicit. We use factur-x 6.8 only as the
version-pinned source of Factur-X 1.09 schemas, code lists and Schematron stylesheets.
KoSIT runs both schema and business-rule checks locally; package asset hashes
are recorded in `django_xrechnung/facturx_rules.json`.
