Run the example project
=========================

The repository includes a complete local Django project in ``example/``. It uses
the installed app and the same fictional fixture as :doc:`../tutorials/first-invoice`.
You need an existing active superuser in its database. The example does not create
accounts or choose production credentials.

Install and configure
-----------------------

With Git installed, obtain the example and install the app into an active virtual
environment:

.. code-block:: console

   git clone https://codeberg.org/fsbraun/django-xrechnung.git
   cd django-xrechnung
   python -m pip install git+https://codeberg.org/fsbraun/django-xrechnung.git
   cd example

For local development of this checkout, replace the pip command with
``python -m pip install -e .`` from the repository root. Install Java and the native
WeasyPrint libraries/fonts as described in :doc:`install`. Install the pinned
validator into a new directory:

.. code-block:: console

   python -m django_xrechnung.kosit /absolute/path/to/kosit

Set these variables in the shell used for every example command. The following
uses a POSIX shell; keep the generated secret stable for that development session:

.. code-block:: console

   export DJANGO_SECRET_KEY="$(python -c 'from secrets import token_urlsafe; print(token_urlsafe(50))')"
   export KOSIT_HOME=/absolute/path/to/kosit
   export JAVA_BIN=java

``DJANGO_SECRET_KEY`` is required and has no hard-coded default. ``KOSIT_HOME``
selects the validator and ``JAVA_BIN`` defaults to ``java``. Optional
``EXAMPLE_DATA_DIR`` sets an absolute data directory; by default the database and
exported documents live under ``example/var/``, which is ignored by Git. Do not
commit local credentials or data.

Migrate and issue the fixture
-------------------------------

.. code-block:: console

   python manage.py migrate
   python manage.py check
   python manage.py create_demo_invoice --owner admin

Replace ``admin`` with the login of your existing superuser. The command prints
``finalized 226.00``, the exported XML/PDF paths, and the invoice's review URL.
The fixture uses fixed dates and amounts, with EUR 100.00 at 19% and EUR 100.00
at 7%. It copies no deployment seller defaults.

The default number is ``INV-DEMO-001``. To create another demonstration invoice:

.. code-block:: console

   python manage.py create_demo_invoice --owner admin --number INV-DEMO-002

Existing numbers are rejected without modifying their invoices. Missing required
runtime tooling or validation failure rolls back fixture creation. If exporting
files fails after finalization, the command reports the review URL so you can
still download the stored documents. ``--output-dir`` selects a different export
directory; filenames use the database ID, not the supplied invoice number.

Review and download
---------------------

.. code-block:: console

   python manage.py runserver 127.0.0.1:8000

Log in at ``http://127.0.0.1:8000/admin/`` and visit
``http://127.0.0.1:8000/xrechnung/`` to review and download the XML and PDF. The
example enables debug mode and accepts local hosts only; use your own project's
deployment settings for a hosted service.

Receive the generated invoice
-----------------------------

After creating the demo invoice, exercise receipt, duplicate admission and retry:

.. code-block:: console

   python example/manage.py receive_demo_invoice --owner admin

Use your existing superuser's login instead of ``admin``. Pass ``--number`` if
you created a different invoice number. Each run creates a demonstration inbox,
receives the stored XML twice, and appends a retry. It prints receipt/attempt
IDs, validation/parsing/reconciliation outcomes and the admin review URL.
The first attempt and original bytes remain unchanged.
