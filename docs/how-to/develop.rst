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
these tests, as the application's CI pipeline does:

.. code-block:: console

   KOSIT_HOME=/path/to/kosit JAVA_BIN=java python -m pytest --require-kosit
   python -m django check --settings=tests.settings
   python -m django makemigrations --check --dry-run --settings=tests.settings
   ruff check django_xrechnung tests docs example
   python -m build

Choose a database backend
-------------------------

Tests run on SQLite by default. Set ``XRECHNUNG_TEST_DB=postgres`` to use
PostgreSQL, which the concurrency tests require because they need independent
connections and real row locking:

.. code-block:: console

   XRECHNUNG_TEST_DB=postgres \
   XRECHNUNG_TEST_DB_NAME=xrechnung_test \
   XRECHNUNG_TEST_DB_USER=xrechnung \
   XRECHNUNG_TEST_DB_PASSWORD=xrechnung \
   python -m pytest --require-kosit

``XRECHNUNG_TEST_DB_HOST`` and ``XRECHNUNG_TEST_DB_PORT`` default to
``localhost`` and ``5432``. Install the driver with
``python -m pip install 'psycopg[binary]>=3.2'``. Tests marked ``concurrency``
are skipped on SQLite.

Measure branch coverage
-----------------------

Coverage is measured with branch coverage enabled, and the configured
``fail_under`` gate fails the run if total coverage regresses:

.. code-block:: console

   KOSIT_HOME=/path/to/kosit JAVA_BIN=java python -m pytest --require-kosit \
       --cov=django_xrechnung --cov-branch --cov-report=term-missing

Raise the gate in ``pyproject.toml`` when coverage improves; do not lower it to
make a run pass. Skipping the official validation tests lowers coverage well
below the gate, so measure with ``--require-kosit``.

Tests cover mixed VAT, seller defaults, credit notes and corrections, permissions,
CSRF, immutable artifacts, failure rollback, XML escaping, German PDF text and
pagination, migrations, and real KoSIT acceptance and rejection. A representative
XML document is in ``tests/fixtures/valid_invoice.xml``; see :doc:`troubleshoot`
for direct validator invocation.

The application CI pipeline also installs a built wheel in a fresh environment
outside the checkout and runs ``tests/installed_smoke.py``. That script migrates
an empty database and creates and downloads validated XML and PDF documents,
including credit notes and corrected invoices.

The same pipeline runs ``tests/example_smoke.py`` against that wheel. It copies the
runnable example to a temporary directory, migrates, supplies a test superuser,
runs ``create_demo_invoice``, and checks the project's admin and protected downloads.
The tutorial and command share ``example/demo/first_invoice.py``.

For documentation changes, follow :doc:`documentation` to build Sphinx with
warnings treated as errors.

Where continuous integration runs
---------------------------------

The workflows in ``.forgejo/workflows/`` can run on a Codeberg account runner;
see :doc:`account-runner` for setup and reporting results on pull requests.

The canonical pipelines are ``.woodpecker/test.yaml`` and
``.woodpecker/docs.yaml``, run by `Codeberg CI <https://ci.codeberg.org>`_ for
the Codeberg repository. These files define the tested Python/Django
combinations, including the PostgreSQL job. The
definitions under ``.github/workflows/`` serve an optional GitHub mirror and are
not the canonical gate.

With Docker and `act <https://nektosact.com/>`_ installed, run the GitHub mirror
locally with ``act push``. Test jobs run in Python containers and connect to
the ``postgres`` service on their private Docker network. No database port is
published on the host, so parallel jobs do not collide with each other or a
local database.

CI allows 180 seconds per KoSIT invocation to accommodate slower runners.
For local tests, set ``XRECHNUNG_TEST_VALIDATOR_TIMEOUT=180`` to use the same
limit. This changes only the test settings; the application's default remains
60 seconds.
