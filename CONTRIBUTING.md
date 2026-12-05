# Working on django-xrechnung

Install the development tools from a checkout:

```bash
python -m pip install -e '.[test,postgres]' build ruff bandit
python -m django_xrechnung.verapdf /path/to/verapdf --java java
KOSIT_HOME=/path/to/kosit VERAPDF_JAR=/path/to/verapdf/cli-1.30.2.jar JAVA_BIN=java python -m pytest --require-kosit --require-hybrid --cov=django_xrechnung --cov-branch --cov-report=term-missing
python -m django check --settings=tests.settings
python -m django makemigrations --check --dry-run --settings=tests.settings
ruff check django_xrechnung tests docs example
bandit -q -c pyproject.toml -r django_xrechnung
make -C docs html
python -m build
```

`pre-commit install` runs the ruff and bandit gates before each commit, so a
failure surfaces locally rather than in CI. Formatting is not gated: keep new
code in the style of what surrounds it.

The docs Makefile creates `docs/.venv` and installs `docs/requirements.txt`.
Run `make -C docs linkcheck` for external links and `make -C docs clean` to
remove generated documentation while retaining the environment.

Two checks need their own settings module, because Django fixes
`AUTH_USER_MODEL` and the database routers at startup. They skip in the ordinary
run, so run them explicitly:

```bash
DJANGO_SETTINGS_MODULE=tests.settings_custom_user python -m pytest tests/test_custom_user.py
DJANGO_SETTINGS_MODULE=tests.settings_routed python -m pytest tests/test_routed_database.py
```

Tests default to SQLite. Select PostgreSQL with `XRECHNUNG_TEST_DB=postgres`
and `XRECHNUNG_TEST_DB_NAME`, `XRECHNUNG_TEST_DB_USER`,
`XRECHNUNG_TEST_DB_PASSWORD`, `XRECHNUNG_TEST_DB_HOST`, and
`XRECHNUNG_TEST_DB_PORT`. PostgreSQL is required for concurrency tests.
`XRECHNUNG_TEST_VALIDATOR_TIMEOUT=180` accommodates slower test runners.

Coverage includes Python subprocesses and saves worker measurements before the
validator replaces the Python process with Java. Install the current test extras
to get the required coverage support. The combined line and branch coverage
threshold is 91%.

Pull request checks are configured in `.forgejo/workflows/tests.yml`.
Use Java 21 for the pinned veraPDF checker. Hybrid invoices are issued without
veraPDF by default, so the `hybrid`-marked tests are what prove the bundled
template's output is PDF/A-3b: keep
`test_what_the_structural_check_issues_passes_verapdf` covering any change to the
template or the WeasyPrint pin. Hybrid checks must run with both
`--require-kosit` and `--require-hybrid`; missing tools fail collection.
Required checks include real KoSIT and veraPDF validation, branch coverage, migrations,
package installation, example smoke checks and Sphinx warnings as errors.
Publishing is configured separately in `.forgejo/workflows/publish.yml` and runs
on version tags without running or waiting for tests and docs. Numeric `x.y.z`
tags must match `django_xrechnung.__version__`, which `pyproject.toml` reads the
package version from, so a release is bumped in one place; uploads use the
repository Actions `PYPI_TOKEN`
secret. Build and inspect the release candidate before tagging.

The sample invoice the README shows lives in `docs/_static/sample/`. Regenerate
it whenever the PDF template or the XML output changes, and commit the result:

```bash
KOSIT_HOME=/path/to/kosit python docs/generate_sample.py
```

It needs `pdftoppm` (poppler-utils) for the image. The date, seller and numbers
are fixed, so the files change only where the rendering did.

Read the Docs uses `.readthedocs.yaml`; the hosted project and repository
connection are configured separately in Read the Docs.
