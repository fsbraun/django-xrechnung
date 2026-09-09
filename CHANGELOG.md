# Changelog

Changes are recorded here before release. The package currently identifies itself
as `0.1.0`; this log does not assert that version has been published to an index.
See the [compatibility and release policy](docs/reference/releases.rst).

## Unreleased

### Added

- Validated XRechnung 3.0.2 UBL invoices, credit notes, and corrected invoices,
  with immutable XML, WeasyPrint PDF, and KoSIT evidence stored at finalization.
- Django admin/review workflow, ownership and permissions, protected document
  downloads, JSON reads, and Python creation/finalization services.
- Mixed German 7%/19% VAT, exemptions, reverse charge, seller/payment defaults,
  and references from credits and corrections to their preceding invoices.
- Sphinx/Furo documentation and a runnable example project sharing the tutorial
  fixture, with a command requiring an existing superuser.
- Real validator, PDF, migration, and installed-package checks.

### Changed

- Project metadata and documentation link to the canonical Codeberg repository.
- Added a documented compatibility and deprecation policy for future releases.

### Upgrade notes

- Apply migrations through `0004` before using the current invoice features.
  Migration `0002` turns prototype records into unassigned drafts; `0003` adds
  adjustment references, and `0004` adds exemption reasons and VAT categories.
- Old unchecked XML exports and manual totals are replaced by validated issuance.
  Finalized invoices and lines cannot be edited through the supported API.
- Legacy configuration options are rejected. See the [configuration reference](docs/reference/configuration.rst)
  and [upgrade guide](docs/how-to/upgrade.rst) before upgrading prototype data.
