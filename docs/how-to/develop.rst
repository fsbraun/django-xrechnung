Develop and test the app
=========================

From a source checkout, activate a virtual environment and install the app and
its test dependencies, together with the build and lint tools:

.. code-block:: console

   python -m pip install -e '.[test]' build ruff

Install the system dependencies and pinned validator described in :doc:`install`.
Run the application tests:

.. code-block:: console

   python -m pytest

Official validation tests are skipped unless ``KOSIT_HOME`` is set. To require
these tests, as the application's CI workflow does:

.. code-block:: console

   KOSIT_HOME=/path/to/kosit JAVA_BIN=java python -m pytest --require-kosit
   python -m django check --settings=tests.settings
   python -m django makemigrations --check --dry-run --settings=tests.settings
   ruff check django_xrechnung tests docs example
   python -m build

Tests cover mixed VAT, seller defaults, credit notes and corrections, permissions,
CSRF, immutable artifacts, failure rollback, XML escaping, German PDF text and
pagination, migrations, and real KoSIT acceptance and rejection. A representative
XML document is in ``tests/fixtures/valid_invoice.xml``; see :doc:`troubleshoot`
for direct validator invocation.

The application CI workflow also installs a built wheel in a fresh environment
outside the checkout and runs ``tests/installed_smoke.py``. That script migrates
an empty database and creates and downloads validated XML and PDF documents,
including credit notes and corrected invoices.

The same workflow runs ``tests/example_smoke.py`` against that wheel. It copies the
runnable example to a temporary directory, migrates, supplies a test superuser,
runs ``create_demo_invoice``, and checks the project's admin and protected downloads.
The tutorial and command share ``example/demo/first_invoice.py``.

For documentation changes, follow :doc:`documentation` to build Sphinx with
warnings treated as errors.
