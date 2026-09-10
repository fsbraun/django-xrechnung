# Working on django-xrechnung

Install the development tools from a checkout:

```bash
python -m pip install -e '.[test,postgres]' build ruff
KOSIT_HOME=/path/to/kosit JAVA_BIN=java python -m pytest --require-kosit
python -m django check --settings=tests.settings
python -m django makemigrations --check --dry-run --settings=tests.settings
ruff check django_xrechnung tests docs example
make -C docs html
python -m build
```

The docs Makefile creates `docs/.venv` and installs `docs/requirements.txt`.
Run `make -C docs linkcheck` for external links and `make -C docs clean` to
remove generated documentation while retaining the environment.

Tests default to SQLite. Select PostgreSQL with `XRECHNUNG_TEST_DB=postgres`
and `XRECHNUNG_TEST_DB_NAME`, `XRECHNUNG_TEST_DB_USER`,
`XRECHNUNG_TEST_DB_PASSWORD`, `XRECHNUNG_TEST_DB_HOST`, and
`XRECHNUNG_TEST_DB_PORT`. PostgreSQL is required for concurrency tests.
`XRECHNUNG_TEST_VALIDATOR_TIMEOUT=180` accommodates slower test runners.

Codeberg Actions is configured in `.forgejo/workflows/tests.yml`.
Required checks include real KoSIT validation, branch coverage, migrations,
package installation, example smoke checks and Sphinx warnings as errors.
The tag publisher waits for tests and docs. Numeric `x.y.z` tags must match
both version declarations; uploads use the repository Actions `PYPI_TOKEN`
secret. Build and inspect the release candidate before tagging.

Read the Docs uses `.readthedocs.yaml`; the hosted project and repository
connection are configured separately in Read the Docs.
