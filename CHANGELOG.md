# Changelog

Releases are recorded here. See the
[compatibility and release policy](docs/reference/releases.rst) for what the
version numbers promise.

## 0.7.0 (2026-12-05)

This release opens the app to invoices between European countries. Upgrade
steps, including what a copied PDF template needs, are in "Upgrade an existing
installation".

### Added

- **Document languages**: French, Dutch, Italian, Spanish and Polish join German
  and English (`document_locale`). The PDF, the VAT notices and the unit
  abbreviations are translated; the admin stays German and English.
- **Peppol BIS Billing 3.0** as an output format (`peppol_ubl`), with the checks
  Peppol adds: addresses in a scheme Peppol routes by, a buyer reference or
  purchase order, and its German rules between German parties. The installer now
  also pins KoSIT's Peppol configuration (BIS 3.0.21), which both backends run and
  which validates received Peppol invoices. `django_xrechnung.peppol` builds what
  an access point provider needs, and `PEPPOL_TRANSPORT` names the host's
  connection to one; the app itself never sends.
- Invoices between countries. Seller, buyer and delivery address take any
  country of the EN 16931 code list, and the invoice currency any of EUR, CHF,
  CZK, DKK, GBP, HUF, ISK, NOK, PLN, RON and SEK, as long as it is the seller's
  VAT accounting currency. VAT IDs, postcodes and IBANs are checked against the
  format of their own country instead of Germany's. Every electronic address
  scheme of the official list is accepted; VAT IDs, the Belgian enterprise
  number and the common national registers get a format check. See the new
  how-to "Invoice across borders".
- `django_xrechnung.profiles`: each output profile states its identifier, its
  syntaxes and what it requires beyond EN 16931.
- EU VAT rules for cross-border invoices:
  - **Notices in the document language.** Reverse charge, intra-community
    supplies, exports and "not subject to VAT" carry their VATEX code and a
    notice in the invoice's `document_locale`, in the XML and on the PDF.
    German invoices read as before.
  - **Exemption codes.** `tax_exemption_code` takes a VATEX code (BT-121) for
    exempt lines, in place of or beside the reason.
  - **Category O** (not subject to VAT) can be issued as Factur-X. The VAT IDs
    are left out, as EN 16931 demands, so it needs `supplier_identifier`.
    XRechnung still refuses O, because its BR-DE-14 contradicts EN 16931.
  - **A VAT accounting currency.** `tax_currency` and `tax_exchange_rate`
    (BT-6, BT-111) let an invoice be in another currency than the one the
    seller accounts for VAT in. Ten non-European currencies were added, USD
    among them.
  - **VAT rates by country and date** for the EU, Norway, Switzerland and the
    United Kingdom. An unusual rate gives a warning instead of an error. The
    new `xrechnung_vat_rates` command compares the table with the European
    Commission's TEDB.
  - **Category suggestions.** `vat.suggest_category()` applies the general EU
    place-of-supply rules. It is shown in the admin and the JSON detail, and a
    line source can leave the category to it.
  - **VAT ID check, opt-in.** `VAT_ID_CHECK` names a check function, for
    example the VIES client in `django_xrechnung.vies`. Its result is kept
    with the draft and in the evidence, and `REQUIRE_VAT_ID_CHECK` makes it
    mandatory for reverse charge and intra-community supplies.

- An invoice view for received documents. **View invoice** in the admin's receipt
  list and receipt review lays an attempt's parsed values out as a readable,
  printable invoice, with notices for the validation and reconciliation outcome.
  It shows the values exactly as asserted and calculates nothing.

### Changed

- The PDF is written entirely in the document language. Before, only the VAT
  labels and notices followed it and the rest was German. Numbers and dates are
  formatted for that language (`1.234,50` and `09.09.2026` in German), quantities
  and prices drop trailing zeros, and the postcode goes where the address's
  country puts it. A copied PDF template receives the values already formatted,
  plus `title`, the address lines and `dates`; see "Customize the PDF".
- The PDF shows the mandate and debited account for a SEPA direct debit and the
  card for a card payment. Before, it always printed credit-transfer details,
  with an empty IBAN for those two.
- XRechnung's own requirements (BR-DE) now apply to XRechnung output only. A
  Factur-X invoice no longer needs a buyer reference, a seller contact or
  electronic addresses, and a postcode only where the country has postcodes.
  XRechnung additionally checks that a delivery address has a city and postcode
  (BR-DE-10, BR-DE-11) before issuing.
- Messages that named German formats now name the country in question, and a
  missing core field reads "Required to finalize the invoice."
- The PDF prints the parties' countries and the invoice currency instead of a
  fixed "Deutschland" and "EUR", and choice labels such as the electronic
  address scheme now follow the document's language.
- A standard-rated line at a rate other than 7 or 19 percent no longer stops a
  German invoice; it gets a warning on the review page, in the admin and in the
  JSON detail (`warnings`). A rate of zero under S is still refused.
- Intra-community supplies (K) and exports (G) no longer require
  `tax_exemption_reason`: without one they carry the standard notice, which now
  names the article of the VAT Directive. Exempt lines (E) need a reason or an
  exemption code.
- Invoices with `document_locale = "en"` now state the reverse-charge notice in
  English ("Reverse charge") instead of German.
- `SourceLine.tax_rate` defaults to None: the standard rate of the seller's
  country for a standard-rated line (19 for a German seller, as before), and 0
  for any other category.
- Factur-X (ZUGFeRD) hybrid invoices are issued without Java by default. The new
  `PDFA_CHECK` setting selects what judges PDF/A-3b conformance: `"structural"`,
  the Python checks of the attachment, embedded XML, XMP metadata and output
  intent that every hybrid already got; `"verapdf"`, those plus veraPDF on every
  PDF; or `"auto"`, the default, which uses veraPDF wherever `VERAPDF_JAR` is
  configured. Projects that set `VERAPDF_JAR` are checked exactly as before;
  projects that did not can now issue hybrids, where finalization used to fail.
  Without veraPDF nothing at issuance verifies the whole of PDF/A-3b, so
  `evidence["hybrid"]["pdfa_check"]` records which check applied and no
  `hybrid_report` is stored. The bundled template's output is verified with
  veraPDF in this project's CI; check a customized template yourself.
- Checks `django_xrechnung.E010` (unknown `PDFA_CHECK`) and `E011` (`PDFA_CHECK`
  is `"verapdf"` without `VERAPDF_JAR`). `W002` and `E006` no longer fire for a
  veraPDF that `PDFA_CHECK` leaves unused.

### Migrations

All four are additive or widen choices; none changes stored values, and issued
XML, PDFs and evidence stay untouched.

- `0033` widens the country, currency and electronic address scheme choices on
  invoices and seller profiles.
- `0034` adds `tax_exemption_code`, `tax_currency`, `tax_exchange_rate` and
  `buyer_vat_check`, offers category O, and extends the currency choices.
- `0035` offers the `peppol_bis_3` profile.
- `0036` offers the document languages fr, nl, it, es and pl.

### Validator pins

- KoSIT's Peppol configuration, validator-configuration-bis 3.0.21, joins the
  pinned artefacts. An installation made with 0.6 keeps validating everything
  else; rerun `python -m django_xrechnung.kosit DIRECTORY` (with
  `--rules-only` for the Java-free backend) before issuing or receiving Peppol
  invoices.

## 0.6.0 (2026-11-23)

### Added

- Validation without Java. `VALIDATOR_BACKEND` selects what runs the pinned
  rules: `"kosit"`, the KoSIT validator on Java as before, or `"python"`, which
  runs the same schemas, Schematron stylesheets, scenario configuration and
  report stylesheet with libxml2 and SaxonC-HE. Install it with
  `pip install 'django-xrechnung[validator]'` and
  `python -m django_xrechnung.kosit DIRECTORY --rules-only`. The default,
  `"auto"`, keeps KoSIT wherever it is installed, so existing projects validate
  exactly as before. Each verdict's evidence records the backend, and an
  invoice's `validator_version` names the engine that judged it. Factur-X hybrid
  output still needs Java, for veraPDF.
  On Linux its process is limited to 1 GiB of memory when it validates a
  received document, as the KoSIT JVM is limited by `-Xmx`.
- Checks `django_xrechnung.E009` (unknown `VALIDATOR_BACKEND`) and `W003` (the
  Java-free backend is selected but SaxonC-HE is not installed).
- `services.create_draft()` and `services.update_draft()`, each one complete
  operation. Both take an optional `actor`: without it they are trusted code,
  with it they act as that user, checking permissions, visibility and allowed
  references through `policy`. `update_draft` locks the draft before checking
  anything and raises `StaleDraft` when `expected_updated_at` no longer matches.
  The JSON API's create and update endpoints now call them.
- `services.replace_lines()`: replace a draft's lines under the same lock and
  checks as `update_draft`. The JSON API's line endpoint now calls it.
- `POST api/invoices/<pk>/adjust/` creates a credit note or corrected invoice
  for invoice `pk` through `services.create_adjustment`, copying its parties and
  lines exactly as the admin does. `create_adjustment` takes an optional
  `actor` and a primary key as well as an invoice; the admin's adjust view now
  passes the user.
- `services.finalize_invoice()` takes an optional `actor` and a primary key as
  well as an invoice. With an actor it checks the finalize permissions and the
  invoice's visibility on the locked row, before anything else. The admin's
  finalize action, the review page and the JSON API now pass the user instead of
  checking on their own, so every write path, from creating a draft to issuing
  it, goes through a service that applies `policy`.

### Deprecated

- `services.create_invoice()`; use `services.create_draft()`. It emits
  `DeprecationWarning` and keeps its old behaviour until it is removed in 0.6:
  `SELLER_DEFAULTS` only, even for a draft that names a seller, and no
  validation.

### Security

- JSON API idempotency keys, on draft creation since 0.3.0 and on the new
  adjust endpoint: two requests with the same key arriving together could both
  create an invoice, because the key was looked up before the transaction and
  recorded after it. The key is now claimed in the same transaction that
  creates the invoice, so the second request waits and returns the first one's
  result. A replay also returned the stored invoice to a user who could no
  longer see it, for example after leaving a seller; it now answers `404`.
- Access checks in the new `policy` module looked up invoices and references in
  the default database while services worked in the invoice's own. With the
  app's tables in several databases, the same primary key in another database
  could authorize a change. `require()` now checks in the invoice's database and
  `check_references()` in the operation's. Not in any released version: it came
  with this release's refactoring; the released API looked in the right place.

### Fixed

- Child processes start on the environment's Python interpreter under an
  embedding server such as uWSGI, which reports its own binary as
  `sys.executable`. Receipt processing and hybrid checks failed there as
  "unavailable".
- A well-formed but impossible date, such as `2026-02-30`, caused a server error
  (500) instead of a field error (400): in the adjust endpoint's
  `invoice_date`, and in `expected_updated_at` on the update and line endpoints,
  where it has done so since 0.3.0. Django's date parsers raise for such dates
  rather than returning nothing; both cases now get the same field error as any
  other invalid date.
- Two simultaneous JSON API updates of a draft, both sent with the same
  `expected_updated_at`, could both succeed, the second silently overwriting the
  first: the freshness check ran without a row lock. The check now runs on the
  locked row, so the second update gets `409`. A test on PostgreSQL holds this.
  The same race in the line endpoint is closed the same way.
- A staff user with invoice permissions but no line-item permissions could save
  a new invoice in the admin while the lines they entered were silently dropped.

### Changed

- **Breaking, JSON API:** `create/` no longer creates credit notes or corrected
  invoices. An `invoice_type` other than `380`, or any `preceding_invoice`,
  returns `400` pointing to `adjust/`, which also copies the lines the old way
  left out. `update/` can no longer change a draft's `invoice_type` or
  `preceding_invoice`. In Python, `create_draft` likewise makes ordinary
  invoices only, and `update_draft` keeps the document type.
- The admin's **Add** form no longer offers the document type, the preceding
  invoice or the adjustment reason: it creates ordinary invoices, and credit
  notes and corrections come from the **Create credit note or corrected
  invoice** action, which copies the lines. On any draft the type and the
  original invoice are read-only. Before, choosing 381/384 on the Add form made a
  correction without the original's lines.
- One seller-defaults rule for every way of creating a draft: the named
  seller's profile, or `SELLER_DEFAULTS` without a seller, never mixed; explicit
  values win, blank strings included. `create_draft` applies it, and the admin
  already did. **The JSON API's create endpoint now applies seller defaults**,
  which it did not before: fields a client leaves out are filled from the
  defaults. Send an empty string to keep a field empty.
- Lines are part of the invoice: the invoice's own permissions now decide
  everywhere who may edit them. The admin's line inline no longer checks the
  line-item permissions, and `policy.ADJUST` no longer includes them, matching
  what the JSON API and the services already did. **This widens access** for
  installations that granted invoice change permission but withheld line-item
  permissions to keep users from editing lines; withhold invoice change
  permission instead.
- Access rules for outgoing invoices live in one new module,
  `django_xrechnung.policy`: named permission sets (`VIEW`, `CREATE`, `EDIT`,
  `FINALIZE`, `ADJUST`, `MANAGE_ALL`), `allowed()`, `require()`, and
  `check_references()`, which moved there from the JSON API. The admin, the JSON
  API, the review pages and the visibility querysets now take their permissions
  from it instead of each listing them. A test keeps permission names out of
  every other module. No behaviour changes.
- Calculations and checks moved from `django_xrechnung.services` into a new
  `django_xrechnung.rules` module: `calculate_totals`, `validate_invoice`,
  `money`, `line_amount`, `Totals` and their helpers. `services` keeps only
  operations (creating, adjusting and finalizing invoices) and re-exports the
  moved names, so existing imports keep working; the documented location is now
  `rules`. `recalculate_line` and `recalculate_invoice`, which keep stored
  totals in step with the lines, moved to `django_xrechnung.models`, next to the
  saves that call them; `services` re-exports them too. No behaviour changes.

### Documentation

- The [retention how-to](docs/how-to/retention.rst) now gives eight years, the
  period for invoices since 2025, counted from the end of the calendar year, and
  covers extended periods during audits and appeals. It previously said ten years
  and counted from the invoice date. A new section shows how to lock documents in
  write-once storage with S3 Object Lock, and how retiring behaves under the lock.

## 0.4.0 (2026-10-03)

This minor release closes the gaps German invoices hit first: any UN/ECE unit
code, Leitweg-ID, VAT ID and GLN addresses, and cash discounts (Skonto). It also
makes the app run on macOS. Upgrading from 0.3.0 requires migrations
**0030–0031**, which change no stored values; see the
[upgrade guide](docs/how-to/upgrade.rst).

### Security

- The JSON write API accepted any `seller`, `series` or `preceding_invoice` by
  id. A user with ordinary invoice permissions could assign drafts to sellers
  they do not belong to, draw numbers from another seller's series (spending one
  of that seller's gap-free numbers), and reference another user's invoice as
  the one being adjusted, which returned its number and date. The admin also
  offered every number series. Both now offer and accept only what the new
  `usable_by` and `adjustable_by` querysets allow, and the API answers a foreign
  id and a missing id alike. Independently of the user, an invoice's number
  series must now belong to its seller (`clean()`, and so finalization). Affects
  0.3.0; earlier versions have no write API or series.

### Added

- Any UN/ECE Recommendation 20 or 21 unit code, instead of only C62, HUR, DAY and
  KGM. The list is the one the pinned rules check (BR-CL-23), in
  `django_xrechnung.codelists`, and a test compares it with an installed validator
  so a rules upgrade cannot leave it behind. Unknown codes are refused when a line
  is saved. The admin suggests twenty common units and accepts any valid code.
  The PDF prints common units by a short name in the document's language
  ("Std.", "Mon.", "pauschal"), other units by their code; templates receive it as
  `unit_label`.
- Electronic addresses by Leitweg-ID (`0204`), German VAT ID (`9930`) and GLN
  (`0088`) besides email, for seller and buyer. Each address is checked against
  its scheme, including Leitweg-ID and GLN check digits, by `clean()`, at
  finalization, on seller profiles and in `SELLER_DEFAULTS`. See the new
  [how-to](docs/how-to/electronic-addresses.rst). The PDF names the scheme next to
  any address that is not an email address.

- Cash discounts (Skonto). `XRechnungCashDiscount` rows on a draft (days,
  percentage, optional base amount; several rows grade the discount) are written
  into the payment terms (BT-20) as XRechnung BR-DE-18 lines,
  `#SKONTO#TAGE=14#PROZENT=2.00#`, in UBL, CII and Factur-X. The PDF states each
  discount in words with its deadline, the amount saved and the reduced amount;
  templates receive them as `discounts`, and `invoice.payment_terms` stays free of
  the `#` syntax. Finalization refuses discounts on credit notes, a base above the
  payable amount, a discount period ending after the due date, and, for
  XRechnung, `#` syntax in the free payment terms that BR-DE-18 would misread.
  Corrected invoices copy the original's discounts. Migration **0031**. See the
  new [how-to](docs/how-to/cash-discounts.rst).

### Documentation

- How to invoice as a Kleinunternehmer under § 19 UStG: category E with the § 19
  notice, with a VAT ID or with only a tax number. Tests hold this to the
  official validator in XRechnung UBL, XRechnung CII and Factur-X.

### Changed

- `supplier_endpoint` and `buyer_endpoint` are `CharField`s instead of
  `EmailField`s, on invoices and seller profiles, since most schemes are not email
  addresses. Email addresses are still validated as before when the scheme is `EM`.
  Code that relied on the form field being an `EmailField` gets a plain text input.

### Fixed

- Long VAT labels such as "Umsatzsteuerbefreit" hyphenate in the PDF's narrow
  VAT column instead of breaking mid-syllable.
- Validation works on macOS. Every invoice failed there with "Validation could
  not complete": macOS answers `EPERM` rather than success when the bounded runner
  kills a process group whose leader has already exited, and Python 3.10-3.12 on
  macOS have no `os.waitid`, which the runner used to watch the validator without
  reaping it. The runner now tolerates `EPERM` and watches through kqueue where
  `waitid` is missing.
- Receiving documents works on macOS. The isolated worker exited at startup
  because macOS refuses an address-space limit. It is skipped on macOS, which
  could not enforce it anyway; the CPU, time, file-size and output limits still
  apply. Receive untrusted documents in production on Linux.

### Changed

- Linux and macOS are the supported host platforms, and the trove classifiers
  say so instead of the generic POSIX. A macOS job in the GitHub workflow runs the
  suite with the real validators on Python 3.10 and 3.14.

## 0.3.0 (2026-10-02)

This minor release adds invoice and integration features and changes
invoice-number uniqueness to be per series. Upgrading from 0.2.0 requires
migrations **0012–0029**; see the [upgrade guide](docs/how-to/upgrade.rst) for
seller mapping, number lookups, document languages and rollback considerations.

### Documentation

- Release status is beta, matching the package metadata. The release policy and
  capability table describe 0.3.0 and compare it with 0.2.0.
- The HTTP reference documents draft creation, editing, line replacement and
  finalization, including permissions, CSRF, creation retries, optional timestamp
  checks and response codes. The upgrade guide covers migrations 0012–0029.
- The VAT guide and Python API reference no longer contradict the supported-invoice
  table about which VAT categories exist. Both now describe S, Z, E, AE, K and G,
  and identify Z, K and G as new in 0.3.0.
- Installation, the tutorial and the extras how-tos install from PyPI instead of
  `git+https://…`, so following a page installs the version that page documents.
  The Codeberg command remains, clearly labelled as the development path.
- `docs/reference/supported-invoices` gained a capability matrix covering
  0.2.0, 0.3.0, and inbound review. Its 0.2.0 column was checked against
  the `0.2.0` tag rather than the working tree.
- Documentation titles read the package version. Development builds carry an
  unreleased-work banner; the 0.3.0 release documentation does not.
- The README describes the current scope — direct debit, card, attachments,
  references, prepaid and instalments — and links to `/en/stable/` rather than
  `/en/latest/`, since it ships with the release.

### Added

- Optional detached XAdES-BES signatures over issued XML (migration 0030 adds
  `signature` and `signature_sha256`). Off until `SIGNING` names a backend.
  `PKCS12Signer` is bundled, and a host can supply its own `Signer` for an HSM or
  a remote service. The invoice XML is left exactly as validated, so UBL and CII
  are signed the same way and `xml_sha256` keeps its meaning. The signature
  downloads from `/api/invoices/<pk>/signature/`, is recorded in
  `evidence["signature"]`, and is checked by `manage.py check` (E009),
  `xrechnung_doctor` and `signing.verify_invoice()`. Needs the new `[signing]`
  extra. See the new [how-to](docs/how-to/signing.rst).

- `document_locale` on the invoice (migration 0029, default `de`): the PDF is
  rendered in the **document's** language, not the reader's. A reader whose
  browser asks for English still gets the document as issued, and re-rendering is
  reproducible. Existing invoices become `de`, which is what they already were.

- The PDF's tax labels are translatable instead of fixed German, so a project
  that supplies its own template gets localized labels without mapping anything.
  They use a message context, because "Reverse charge" already exists as a
  category name with longer wording than a narrow table column wants.

- Writable JSON endpoints to create drafts, update invoice fields, replace lines
  and finalize invoices. They use session authentication, CSRF and invoice
  permissions, with explicit writable fields. Creation supports per-user
  `Idempotency-Key` retries (migration 0028); field and line updates accept
  `expected_updated_at` and return 409 when that timestamp differs. See the
  [HTTP reference](docs/reference/http-api.rst) for payloads and limitations.

- `django_xrechnung.line_sources`: fill an invoice from a host project's own
  models. A host yields `SourceLine` values — from a plain iterable or anything
  with a `get_invoice_lines()` method — and `materialize_lines()` copies them onto
  the draft as ordinary invoice lines, with allowances if the source supplies them.
  Migration 0027 adds `source_type`, `source_id` and `source_version` to lines.
  See the new [how-to](docs/how-to/line-sources.rst).

  **Lines are copied, never referenced, and the provenance is plain text rather
  than a foreign key.** A line pointing at an order line would change what an
  already-issued invoice says whenever that order was edited, and the document
  would stop being a record of what was sent. `source_version` keeps the trail:
  a later change to the host record shows up as a difference instead of silently
  rewriting the past.

  Refuses an invoice that already has lines unless `replace=True`, a finalized
  invoice, and a source that yields nothing or the wrong type. One transaction
  throughout, so a source that fails halfway leaves no partial lines and a failed
  `replace=True` restores the original lines.

- Host hooks: `django_xrechnung.hooks` provides `invoice_finalizing`,
  `invoice_finalized` and `document_received`, with stated guarantees. See the
  new [how-to](docs/how-to/hooks.rst).

  `invoice_finalizing` fires inside the issuing transaction, before a number is
  allocated and before anything is rendered: a receiver that raises **stops the
  issuance**, nothing is stored and no number is spent. It is also where a host
  can impose its own `invoice_number`.

  `invoice_finalized` fires after commit, when the invoice is issued and cannot be
  taken back. A receiver that raises is logged, the remaining receivers still run,
  and the caller is not told the issuance failed — because it did not. It is
  **not a delivery queue**: `on_commit` callbacks are lost if the process dies
  after committing, so work that must survive a crash belongs in a durable row
  that a worker picks up.

  `document_received` fires after an inbound receipt commits, and only for
  genuinely new bytes: ingestion is idempotent, so a resubmission does not look
  like a second arrival.

- Invoice number series and automatic allocation. `InvoiceNumberSeries` and
  `InvoiceNumberCounter`: leave `invoice_number` empty and the invoice takes the
  next number from its seller's series when it is issued. Supply one and it is
  used as it stands, touching no counter, so hand-numbering cannot leave a hole in
  an automatic series. Migrations 0023-0025. See the new
  [how-to](docs/how-to/numbering.rst).

  Numbers are consecutive among **committed** invoices, per seller, series and
  year. A failed issuance releases its number with the rest of its transaction; an
  issued invoice keeps its number even if later credited; issuing twice returns
  the original number without advancing the counter. Allocation happens inside the
  issuing transaction and before rendering, because the number is part of the XML
  and the PDF, and the counter row stays locked until that transaction commits.

  **Proven on PostgreSQL**, where concurrent issuance in one series produces no
  gaps and no repeats, two sellers issue independently, and a failure among
  concurrent issuers leaves no gap. SQLite has no row-level locking, so those
  tests skip there rather than passing without testing anything.

### Fixed

- **A reader's locale could not previously be proven harmless.** Issued artifacts
  were locale-independent only because nothing was translated; that is now an
  invariant with tests behind it, covering stored XML, PDF bytes and both hashes.
  Exemption reasons stay untranslated on purpose: they reach BT-120 in the issued
  document, and the legal text of an invoice must not depend on the language of
  whoever triggered issuance.

- `tests/test_translations.py` understands message contexts. Its compiled-catalogue
  check looked entries up by bare msgid, so a contextual entry could differ between
  the `.po` and the `.mo` without the check noticing.

### Changed

- **Invoice numbers are now unique per series rather than globally.** Two sellers
  may legitimately both issue `2026-0001`. Invoices belonging to no series keep
  the old global uniqueness, preserved by a second constraint that exists because
  SQL does not compare two NULL series with each other — without it the upgrade
  would have quietly allowed duplicates that were previously impossible. Migration
  0024 puts every existing numbered invoice into a legacy series so the guarantee
  is unbroken; it asserts nothing about which entity issued them.

- `invoice_number` may be blank on a draft, which is what asks for automatic
  numbering. A draft that has neither a number nor a seller with a default series
  is reported while it is edited rather than only when issuing fails.

- Three more VAT categories: **Z** (zero rated), **K** (intra-community supply) and
  **G** (export, VAT not charged), beside the existing S, E and AE. All six can
  appear on one invoice. Migration 0021.

  **Z is not the same as exempt**, and getting that wrong produces rejected
  invoices: Z must *not* carry an exemption reason (BR-Z-10), where E, K and G each
  require one. K additionally needs the buyer VAT ID (BR-IC-02) and a delivery
  address (BR-IC-12) — an intra-community supply has to say where the goods went.
  K and G carry the `VATEX-EU-IC` and `VATEX-EU-G` codes.

  No reliable written source for these rules was available, so each was established
  by putting real documents through the pinned validator and recording which rules
  they broke. The rule identifiers above are the validator's own and the test suite
  asserts every one of them. See the
  [how-to](docs/how-to/vat-categories.rst) for the table.

- **Category O (outside the scope of VAT) is deliberately not offered.** It cannot
  be expressed in an XRechnung 3.0 document: the national rule `BR-DE-14` requires
  the element *VAT category rate* (BT-119) on every breakdown, while EN 16931's
  `BR-O-10` forbids it for O. Supplying it and omitting it are both rejected, so
  there is no valid document to produce. Offering O would only let you build
  invoices that cannot be issued.

- SEPA direct debit (BG-19) and card payment (BG-18) beside the existing credit
  transfer. `payment_means_code` now accepts `59` and `48`, and which details
  finalization requires follows from it: a direct debit needs the mandate
  reference (BT-89), creditor identifier (BT-90) and debited IBAN (BT-91), a card
  payment needs the masked number (BT-87). `payment_account` is required only for
  a credit transfer, since an invoice collected by debit names no account to pay
  into. Migration 0020. See the new [how-to](docs/how-to/payment-means.rst).

  **Only the masked tail of a card number can be stored:** at most six digits
  anywhere in the value, checked in `clean()` rather than at finalization, so a
  full card number cannot reach the database even on a draft that is never issued.
  This application should not become a place where card credentials are kept.

  BT-90 has no element of its own in EN 16931 and travels as a seller
  identification with `schemeID="SEPA"`.

- Supporting documents (BG-24): `XRechnungAttachment`, with a reference (BT-122),
  description (BT-123), an external location (BT-124) or an embedded file
  (BT-125). Migration 0019. See the new [how-to](docs/how-to/attachments.rst).

  Embedded files are limited to the types XRechnung permits — PDF, PNG, JPEG, CSV,
  XLSX, ODS — and to 10 MB, because the bytes are base64-encoded into the XML that
  the validator then has to parse. An unsupported type is refused here rather than
  sent and rejected at the far end.

  **An external location is written out but never retrieved.** Fetching a URL found
  in invoice data would make issuance depend on a third party's server and turn
  this application into a request forwarder; a test asserts that issuing an invoice
  opens no external URLs.

- Document references and a delivery party. Purchase order (BT-13), sales order
  (BT-14), contract (BT-12), project (BT-11), despatch advice (BT-16), receiving
  advice (BT-15) and tender or lot (BT-17), plus a deliver-to name, location
  identifier and address (BG-13/BG-15) for when the goods went somewhere other than
  the buyer. All optional; an invoice that sets none of them is unchanged.
  Migration 0018. See the new [how-to](docs/how-to/references.rst).

  UBL writes these in the order its schema fixes, and CII fills the matching
  agreement and delivery fields including `ShipToTradeParty`. The delivery address
  is emitted only once a street, postcode or city exists: `delivery_country`
  defaults to `DE`, and a country code on its own is not an address — writing one
  would tell the recipient something the sender never said.

- Prepaid amounts (BT-113) and a signed rounding amount (BT-114) on an invoice,
  with `payable = net + VAT - prepaid + rounding`. Neither touches the VAT
  breakdown: paying early changes what is left to transfer, not what is owed in
  tax. `Totals` gains `tax_inclusive` (BT-112), which is only the same as the
  payable amount when nothing was prepaid — UBL now writes both, plus
  `PrepaidAmount` and `PayableRoundingAmount` in schema order, and CII fills
  `TotalPrepaidAmount`, `RoundingAmount` and a `DuePayableAmount` distinct from
  `GrandTotalAmount`. The prepaid amount cannot exceed the tax-inclusive total,
  rounding is capped below one currency unit, and what remains must be positive.
  Migration 0015.

- `XRechnungInstalment`, a payment schedule that must add up to exactly the amount
  payable; finalization refuses the invoice otherwise, naming both figures.
  Migration 0016. See the new [how-to](docs/how-to/prepaid-and-instalments.rst).

  **The schedule travels as payment-terms text (BT-20), not structured XML.** EN
  16931 has no instalment elements: asked directly, the pinned validator answers
  `[UBL-CR-459] A UBL invoice should not include the PaymentTerms Amount` and
  `[UBL-CR-463] ... the PaymentTerms PaymentDueDate`. Emitting them would produce
  documents that pass here and are rejected elsewhere, so the schedule is appended
  to your own payment terms instead, which are kept. A test asserts those elements
  stay absent, so this cannot be quietly "improved" later.

- Seller profiles, so one installation can bill for several legal entities.
  `SellerProfile` holds an entity's seller and payment details; creating a draft
  copies them onto the invoice exactly as `SELLER_DEFAULTS` always did, and the
  issued document never reads them back through the link. Correcting a typo in a
  profile therefore cannot change what an already-issued invoice says.
  `SellerMembership` says who may act for a seller. Migrations 0013 and 0014 add
  the tables and an optional `seller` on invoices and inboxes. See the new
  [how-to](docs/how-to/multiple-sellers.rst).

  Membership is **additional** to the access rules you already had: a user sees an
  invoice if they own it, or belong to its seller, or hold `manage_all_invoices`.
  Nothing changes for a single-owner installation, and `SELLER_DEFAULTS` keeps
  filling drafts for anyone who never creates a profile.

  0014 creates one profile from `SELLER_DEFAULTS` but attaches no existing
  invoices to it. Doing so would assert that whoever your settings name today
  issued everything already in the database — a guess about the past, and a wrong
  one on any installation whose settings changed or that billed for more than one
  entity. Existing invoices stay visibly unmapped instead.

- `django_xrechnung.sellers`, the supported way to map existing records to a
  seller. `assign_seller()` sets the link on one invoice, finalized or not;
  `assign_seller_to_unmapped()` claims every invoice that has no seller yet. This
  exists because finalized invoices refuse ordinary edits, which would have left
  the upgrade path above as a procedure the application could not carry out.
  Assigning a seller is allowed on a finalized invoice because the link is not
  part of the document; stored bytes, hashes, evidence and `finalized_at` are
  untouched, and nothing is re-rendered or re-validated.

- Discounts and surcharges on an invoice line: `XRechnungLineAllowanceCharge`,
  the EN 16931 line allowance (BG-27) and line charge (BG-28). Each carries a
  positive amount, an optional base amount and percentage, and a reason or reason
  code — one of the two is required, as the standard requires. Saving or deleting
  one recalculates the line net amount and the invoice totals, so a discounted
  line is taxed on the discounted amount under its own VAT category and rate.
  Both syntaxes carry the individual entries rather than only the net: UBL writes
  `cac:AllowanceCharge` on the line, CII `ram:SpecifiedTradeAllowanceCharge`. The
  PDF lists them under the line, the invoice JSON under `allowance_charges`, and
  credit notes and corrected invoices copy them with the lines they adjust.
  Migration 0012 adds the table. See the new
  [how-to](docs/how-to/allowances.rst).

  A stated calculation must produce the stated amount: when a base amount and a
  percentage are both given, the amount must equal their product rounded to the
  cent. A percentage without a base amount is rejected for the same reason. A
  line's net amount may not fall below zero, and finalization names the line where
  it does, because none of the target syntaxes express that in the supported
  scenario. Document-level allowances and charges (BG-20/BG-21), which carry a VAT
  category of their own, are not part of this change.

## 0.2.0 (2026-09-12)

Everything since `0.1.0`, which shipped UBL issuance with the documents held in
database columns. This release adds CII and Factur-X hybrid output, inbound
receipt processing against the pinned validator, and moves every stored document
out of the database into a configurable Django storage.

Upgrading from `0.1.0` requires migrations `0005`–`0011`. Migration `0010` moves
issued XML, PDFs and reports into storage; read
[the upgrade guide](docs/how-to/upgrade.rst) and configure `ARTIFACTS` before
running it, because the migration writes to whatever is configured when it runs.
Back up the database and the storage.

### Breaking changes

- `XRechnungInvoice.xml_content` and `pdf_content` are no longer database
  columns. They remain readable as properties, returning the same text and bytes
  as before, but they cannot be assigned, filtered on in a queryset, or written
  through `update()`. The documents live in `invoice.xml` and `invoice.pdf`, and
  `django_xrechnung.artifacts.read_artifact()` reads either. Migration `0010`
  moves existing documents and copies them back if reversed.
- Document downloads return a streaming `FileResponse`. The bytes, headers and
  status codes over HTTP are unchanged; a caller holding the response object in
  process reads `response.streaming_content` instead of `response.content`.
- A download whose file is not in storage answers `410 Gone` rather than raising.
  Retiring a document is what normally produces this; see
  [the retention guide](docs/how-to/retention.rst).
- Removing a finalized invoice or receipt evidence goes through
  `django_xrechnung.retention`. The models still refuse an ordinary `delete()`,
  and there is now a supported way to do it deliberately.
- `manage.py check` reports configuration mistakes that previously surfaced only
  when an invoice was finalized (`django_xrechnung.E001`–`E008`,
  `W001`–`W002`). A project carrying a bad setting will fail its startup checks
  where it used to start and fail later.
- Legacy configuration keys are rejected outright: `XML_VALIDATION`, `CURRENCY`,
  `DEFAULT_TAX_RATE`, `REQUIRE_TAX_ID`, `ALLOW_NEGATIVE_AMOUNTS`,
  `XML_NAMESPACE`, `DATE_FORMAT`, `DECIMAL_PLACES`, `MAX_INVOICE_NUMBER_LENGTH`.
  Validation is mandatory and invoice values belong on the models.
- Issuing an invoice requires a POSIX host: the validator runs under process and
  resource limits this package sets itself.
- Invoice and line text containing control characters XML forbids is rejected on
  save, where SQLite previously stored it and PostgreSQL raised a driver error.

### Added

- Selectable CII XRechnung / Factur-X EN 16931 output using drafthorse and one
  frozen calculated snapshot shared with UBL and WeasyPrint.
- Factur-X PDF/A-3b output with exact CII attachment, XMP/ICC checks, pinned
  veraPDF runtime validation and revalidation of extracted XML. Separate `cii`
  and `hybrid` extras and a checksum-pinned veraPDF CLI installer.
- Migration 0009 adds format choices, artifact hashes and XML/PDF/A evidence;
  existing issued bytes stay unchanged and are marked legacy/unattested.
- Read-only inbound party/line/amount snapshots, Decimal reconciliation with
  explicit unsupported outcomes, and preservation of unmodeled XML paths.
  Migration 0007 leaves earlier attempts unchanged. CII parsing uses drafthorse
  through the `inbound` extra.
- Shared `receive_document` command and scoped, CSRF-protected admin upload,
  review, downloads and append-only retries; runnable receipt example.
- Immutable inbox receipts and append-only processing attempts, with scoped
  deduplication, bounded XML inspection, retained KoSIT reports, and explicit retries.
- CII XRechnung and five Factur-X profile validation routes, pinned schema and
  Schematron evidence, and bounded PDF attachment extraction via the `inbound` extra.
  Migration 0006 retains extracted XML and hashes on immutable attempts. Ambiguous,
  encrypted and XML-free PDFs remain retained with findings. Original evidence is never overwritten.
- Validated XRechnung 3.0.2 UBL invoices, credit notes, and corrected invoices,
  with immutable XML, WeasyPrint PDF, and KoSIT evidence stored at finalization.
- Django admin/review workflow, ownership and permissions, protected document
  downloads, JSON reads, and Python creation/finalization services.
- Mixed German 7%/19% VAT, exemptions, reverse charge, seller/payment defaults,
  and references from credits and corrections to their preceding invoices.
- Sphinx/Furo documentation and a runnable example project sharing the tutorial
  fixture, with a command requiring an existing superuser.
- Real validator, PDF, migration, and installed-package checks.
- `manage.py xrechnung_doctor` verifies Java, the validator installation and its
  prepared scenarios, PDF rendering, the optional extras and a configured daemon, and
  exits non-zero when something required is missing. `manage.py check` now also reports
  the parts of this that cost nothing to probe: an unset `KOSIT_HOME` is a warning
  because drafting works without it, a broken path or URL is an error
  (`django_xrechnung.W001`–`W002`, `E005`–`E007`).
- The review page lists what still prevents issuing a draft, using `validate_invoice()`
  so no validator is needed, instead of only reporting it when finalization fails.
- `ARTIFACTS` setting and `django_xrechnung.artifacts`, with an optional
  `django-xrechnung[filer]` extra for filing documents in the django-filer media
  library. See the configuration reference and the new retention how-to.
- Retention how-to: where documents live, how to verify a stored file against the
  hash the evidence manifest attests, and how to retire one without leaving a row
  pointing at nothing.
- `django_xrechnung.retention`, the supported way to remove stored documents when
  their retention period ends. `retire()` deletes the files and clears the paths,
  keeping the row, its hashes and its evidence; `delete_record()` removes the row
  too, refusing to orphan an adjustment or a receipt's attempts. The models still
  refuse an ordinary delete, which is what made this necessary: the previous
  documentation described a procedure the application had no way to complete.
- `manage_all_inboxes`, the inbound counterpart of `manage_all_invoices`. Access
  across owners no longer requires a superuser, so a shared mailbox can be worked
  by someone whose job that is. Migration 0011 adds it.
- `django_xrechnung.E008` reports a broken `ARTIFACTS` setting from
  `manage.py check` and `xrechnung_doctor`, resolving the storage and both path
  patterns the way a write would.
- The package version is declared once, in `django_xrechnung.__version__`;
  `pyproject.toml` reads it from there and the publish workflow checks the tag
  against it.
- README links point at Read the Docs and Codeberg instead of paths inside the
  repository. Relative links do not survive on PyPI, which renders the README with
  no repository around it, so every documentation link on the project page was
  dead. `Documentation` and `Changelog` are now in the project URLs as well, and
  the install instruction is `pip install django-xrechnung` rather than a git URL.
- The documentation landing page is a set of Diátaxis cards rather than a list of
  every page. Each quadrant has its own index — `tutorials/`, `how-to/`,
  `reference/`, `explanation/` — which groups its pages instead of presenting
  twelve how-to guides as one flat run. Adds a `sphinx-design` docs dependency.

### Changed

- Retiring a document now actually answers `410 Gone`. Downloads stream from
  storage instead of reading the whole document into memory, and a file that is
  missing — retired, or lost some other way — is reported as gone rather than as a
  server error. `retire()` clears the path in the same transaction that deletes the
  file, so a row can never be left pointing at something that is not there.
- Artifact fields resolve their storage when a document is written, not when the
  module is imported. Django resolves a `FileField`'s `storage=` callable once, at
  class definition, which for an installed app is too early: a broken `ARTIFACTS`
  aborted the import that `manage.py check` needed in order to report it, and an
  override never reached the fields, so the filer backend was writing to the
  default storage under every test that configured it. `ARTIFACTS['PATTERN']` now
  applies to the filer backend too, instead of writing every document to the root
  of filer's private storage.
- Filing a document in the django-filer library can no longer cost the document.
  A library failure previously aborted ingestion before the receipt was validated,
  or rolled back the attempt that recorded it; it is now logged and the document is
  unaffected. Attempts are catalogued after they commit, like receipts.
- The JSON invoice list is paginated at `PAGINATION_SIZE` like the HTML list, and
  fetches each adjustment's preceding invoice with the page instead of one query
  per row. It returns `count`, `page`, `pages` and `page_size` alongside `invoices`
  and accepts `page` and `page_size`.
- **Validate and finalize selected invoices** refuses more than twenty at a time.
  Each one is a validator run and a PDF render inside the request, so a large
  selection timed out the browser while invoices were still being issued behind it.
- Receipt and attempt digests are computed from the bytes in hand rather than by
  reading each file back out of storage immediately after writing it.
- Documents are stored as files, not database rows. `xml`, `pdf`,
  `validation_report`, `hybrid_report`, `ReceivedDocument.original`,
  `ValidationAttempt.report` and `extracted_xml` are read-only `FileField`s on a
  configurable storage; the database keeps only their paths and hashes. Tables no
  longer grow with every invoice issued, and documents can be moved onto cheaper
  storage without a schema change. New `ARTIFACTS` setting selects the storage and
  the path pattern; `BACKEND: "filer"` additionally registers each file in the
  django-filer media library, and requires an explicit `FOLDER`. Read stored bytes
  with `django_xrechnung.artifacts.read_artifact()`; `invoice.xml_content` and
  `invoice.pdf_content` remain as read-only properties. Migration 0010 copies
  existing documents into storage before dropping the columns and copies them back
  on reverse, so neither direction loses a document.
- The admin asks for one **Output format** instead of three fields that must agree.
  Only four of their eight combinations are valid, and `clean()` used to reject the
  rest after the fact. The fields are still stored, and `invoice.output_format` reads
  and writes the selection by name.
- The review page and invoice list are translated. Every user-visible surface is now
  localized; the PDF stays German by design.
- A rejected receipt lists the rules it broke before the parsing notes, so the reason
  is the first thing shown rather than the last.
- One-shot validator and veraPDF processes run with `-XX:TieredStopAtLevel=1`: they
  validate a single document and exit, so the C2 compiler never repays its cost
  (measured 5.9s to 3.8s). A long-lived daemon deliberately does not use it.
- The declared tooling is the tooling that runs. `bandit` is now a CI gate and a
  pre-commit hook, with the four `urlopen` findings resolved rather than muted:
  `daemon_version()` shares the scheme guard `daemon_report()` already had, so a
  `KOSIT_URL` of `file://` is refused before anything is opened. The unenforced
  `mypy`, `black` and `isort` configuration is gone; `ruff check` (which includes
  the import-order rules) stays the lint gate. CI also tests Django 6.0, which
  `Django>=5.2,<6.2` allows and the matrix skipped, and checks that the German
  catalogue still covers the strings the code marks. `tests/test_translations.py`
  checks the catalogue is complete, unfuzzy and compiled; two entries had gone
  missing and one was a fuzzy guess that said "invoices" where it meant "inboxes".
- Hybrid issuance no longer validates the embedded XML a second time. The extracted
  bytes are already compared byte for byte with the document the validator accepted,
  and finalization now confirms independently that their SHA-256 equals the issued
  `xml_sha256`, which is a stronger claim than re-running a deterministic validator on
  identical input. This removes a JVM start and a full validation per hybrid invoice.
  The `embedded_validation_report` field is gone; `evidence["hybrid"]` records
  `attachment_sha256` and `embedded_matches_validated` instead.
- The validator installation is verified once per process rather than once per
  document, and re-verified when manifest.json changes. Hashing a 16 MB installation
  took about as long as reading it, on every single validation.
- Validation messages are translatable and translated into German. Field labels were
  already localized, but the message a user has to act on was not. Messages that mean
  the Python API was called incorrectly stay in English, because a developer reads
  those. "Only standard-rated German VAT at 7% or 19% is supported." lost its literal
  percent signs, which made gettext treat it as a printf format string.
- Each validation route now loads only the scenarios it can actually select. The
  XRechnung route no longer compiles the installation's Extension, CVD and generic
  EN 16931 Schematron rules, which `route()` never sends a document to. A test
  asserts the configuration matches what `route()` can return, so the two cannot
  drift apart.
- New `KOSIT_URL` setting: with it set, documents are validated by a running KoSIT
  daemon instead of a new process per document, which is substantially faster.
  `KOSIT_HOME` is still required, the verdict is still read from the returned report,
  and a status disagreeing with that report, an unreachable daemon or one reporting an
  unexpected version are all treated as validator failures rather than invoice
  outcomes. Attempts record `evidence['transport']`. See the installation guide.
- Issuance and receipt validation are separate paths. `finalize_invoice()` now calls
  `validation.validate_generated()`, which validates the bytes just serialized without
  the untrusted-input pipeline: no detection subprocess, no parsing, no reconciliation
  of the document against itself. A plain finalization runs one subprocess instead of
  two. `validate_document()`/`validate_xml()` keep the bounded, isolated behaviour and
  remain the entry point for documents you did not generate.
- The Factur-X scenario repository is prepared once per process and reused instead
  of being copied on every validation. The installation is hard-linked rather than
  copied and is never modified. `inbound_profiles.merged_scenarios()` builds one
  configuration covering every pinned route, for a single long-lived validator
  instance; per-invocation validation keeps the smallest configuration per route,
  because KoSIT compiles every scenario's Schematron at startup (measured: ~2.5 s
  more per run for an all-routes configuration). `facturx_scenario()` is replaced by
  `scenario_repository()`, and attempts record `evidence['repository']`.
- The KoSIT invocation moved to `django_xrechnung.kosit_runner` and the bounded
  subprocess runner to `django_xrechnung.bounded`, so both callers depend on them and
  neither depends on the other. This removes the circular import between `validation`
  and `inbound_processing`. All previously importable names still resolve from their
  old modules.
- Outbound validation uses the shared bounded, profile-specific result interface.
  PDF overrides receive frozen values; issuance requires a POSIX host.
- Project metadata and documentation link to the canonical Codeberg repository.
- Added a documented compatibility and deprecation policy for future releases.
- Supported Django versions are now 5.2 LTS and 6.1; the requirement widened from
  `Django>=5.2,<6.1` to `Django>=5.2,<6.2`, and Python 3.13 and 3.14 are declared.
  Django 6.0 installs but is not exercised by any job.
- Invoice and line-item text containing control characters that XML forbids is
  now rejected when saving, instead of relying on the database to refuse it.
  SQLite previously stored such text and PostgreSQL raised a driver error.
- `XRechnungInvoiceAdmin.get_actions()` accepts Django 6.1's `action_location`
  argument, removing a deprecation that becomes an error in Django 7.0.

### Fixed

- `python -m django_xrechnung.verapdf` no longer requires Django. The installer owns
  its pinned version and checksum, as `kosit.py` already did, instead of importing
  them from `hybrid`, which imports Django. `hybrid` re-exports both names.

### Testing

- Continuous integration is split into parallel jobs: the database matrix (Python,
  Django and backend) no longer installs the validator, the validator-backed tests
  run once on SQLite because they are backend-independent, and building and verifying
  the wheel is its own job. The coverage gate is enforced on the validator run, which
  is the only one that exercises every path.
- Continuous integration runs on Codeberg Actions via `.forgejo/workflows/`, covering
  the oldest and newest supported Django/Python pairs and a PostgreSQL job.
  `.github/workflows/` is retained as an optional mirror.
- Tests run against PostgreSQL with `XRECHNUNG_TEST_DB=postgres`, including new
  concurrent-finalization tests that require real row locking.
- Branch coverage is enabled with a non-regressing `fail_under` gate, and every
  failure exit in validation, finalization, and access control is exercised.

### Upgrade notes

- Apply migrations through `0011`. `0002` turns prototype records into unassigned
  drafts; `0003` adds adjustment references; `0004` adds exemption reasons and VAT
  categories; `0005`–`0007` add inbound receipts, extracted XML and parsed
  snapshots; `0008` adds translated labels; `0009` adds output selections and
  issuance evidence; `0010` moves stored documents out of the database into the
  configured storage; `0011` adds the `manage_all_inboxes` permission. The
  [upgrade guide](docs/how-to/upgrade.rst) describes each migration and what
  reversing it discards. A release installed from `0.1.0` starts at `0005`.
- Invalid `DJANGO_XRECHNUNG` values now raise `ImproperlyConfigured` consistently
  and are reported by `manage.py check` as `django_xrechnung.E001`–`E008`. Bad
  `VALIDATOR_TIMEOUT` or `VALIDATION_LIMITS` values previously escaped
  finalization as a `ValueError`, which views and the admin action did not handle.
- Old unchecked XML exports and manual totals are replaced by validated issuance.
  Finalized invoices and lines cannot be edited through the supported API.
- Legacy configuration options are rejected. See the [configuration reference](docs/reference/configuration.rst)
  and [upgrade guide](docs/how-to/upgrade.rst) before upgrading prototype data.
