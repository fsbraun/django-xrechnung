Compatibility and release policy
==================================

Release status
----------------

The project is alpha. Released versions are published to PyPI as
`django-xrechnung <https://pypi.org/project/django-xrechnung/>`_; the current
release is 0.2.0. ``django_xrechnung.__version__`` is the version, and
``pyproject.toml`` reads it from there; it matches the tag it was built from. Changes
awaiting the next release are listed under **Unreleased** in the repository's
:download:`changelog <../../CHANGELOG.md>`.

Release notes describe migrations, changed defaults, runtime requirements,
validator/rule pins, and actions required of integrators. A release is not
advertised as available from PyPI until an index installation has been verified.

Versioning
------------

Use major.minor.patch versions. During 0.x, minor releases may introduce documented
breaking changes; patch releases preserve the documented integration surface except
for necessary security or invoice-conformance fixes. There is no promise that
unreleased commits remain compatible with one another.

From 1.0, incompatible changes to the supported integration surface require a major
release, additions a minor release, and compatible fixes a patch release. A supported
Python/Django branch may be retired in a minor release only after notice in the
preceding minor release and documentation of the replacement support matrix.

Supported integration surface
-------------------------------

The compatibility policy covers documented model fields and relationships, public
Python services, settings, URL names and HTTP/JSON contracts, and the documented
PDF template path and context. Private helpers, raw SQL access, generated HTML
structure, and internal serializer implementation are not extension contracts.

Do not require byte-identical output from newly finalized invoices after a renderer,
font, or validator upgrade. Already finalized XML, PDF, and original validation
reports must remain retrievable without being regenerated.

Deprecation and migrations
----------------------------

For a planned removal or rename, first document the replacement, affected release,
and migration steps in the changelog and reference. Keep the deprecated interface
for at least one released minor version before removal. From 1.0, removal also
requires a major release. Emit ``DeprecationWarning`` for callable/settings paths
where practical and test the replacement; for models, URLs, and templates supply
explicit migration or override instructions.

Database changes must preserve issued artifacts and evidence. Prefer additive
migrations and compatibility adapters before removing fields or changing constraints.
Test upgrades from the preceding supported schema. Destructive or irreversible
migrations must be identified in release notes with a backup/recovery procedure.

Security and mandatory conformance corrections can shorten the notice period.
Explain the reason, affected inputs or interfaces, and required upgrade steps in
release notes. Such exceptions must not silently rewrite issued documents or
weaken mandatory validation.
