# Changelog

Releases are recorded here. See the
[compatibility and release policy](docs/reference/releases.rst) for what the
version numbers promise.

## Unreleased

### Added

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
