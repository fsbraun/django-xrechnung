Install in a Django project
===========================

Requirements
------------

See the Python and Django version badges in the
`README <https://codeberg.org/fsbraun/django-xrechnung#readme>`_ for published
release compatibility. For a source installation, ``pyproject.toml`` declares
the dependencies that pip resolves.

The application host needs POSIX process/resource limits, Java 11+ for KoSIT,
and Pango 1.44+ with fonts for WeasyPrint 70. Use Java 21 for hybrid output. On Debian/Ubuntu, install the PDF dependencies:

.. code-block:: console

   sudo apt-get install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core

For other platforms, follow the `WeasyPrint installation instructions
<https://doc.courtbouillon.org/weasyprint/stable/first_steps.html>`_.

Install and wire up the app
---------------------------

With Git installed and your project's virtual environment active, install from
Codeberg:

.. code-block:: console

   python -m pip install git+https://codeberg.org/fsbraun/django-xrechnung.git

For a new development project, run ``django-admin startproject demo`` and change
into ``demo``. Keep Django's generated authentication, sessions, messages,
CSRF middleware, and template configuration. Add ``"django_xrechnung"`` to
``INSTALLED_APPS`` in your project settings and add its URLs to the project URLconf:

.. code-block:: python

   from django.contrib import admin
   from django.urls import include, path

   urlpatterns = [
       path("admin/", admin.site.urls),
       path("xrechnung/", include("django_xrechnung.urls")),
   ]

   # In settings.py, use the admin login for this example project:
   LOGIN_URL = "/admin/login/"

.. code-block:: console

   python manage.py migrate

Install the validator
---------------------

Choose a new directory; the installer refuses to overwrite an existing directory:

.. code-block:: console

   python -m django_xrechnung.kosit /absolute/path/to/kosit

The installer downloads the pinned public validator and rules, checks SHA-256
checksums, and writes an installation manifest. Configure their location in settings:

.. code-block:: python

   DJANGO_XRECHNUNG = {
       "KOSIT_HOME": "/absolute/path/to/kosit",
       "JAVA_BIN": "java",
       "VALIDATOR_TIMEOUT": 60,
   }

For deployment, make the installation readable but not writable by the application
user. Validation runs locally; invoice data is not sent to the download servers.
To install from previously downloaded archives, pass ``--validator-archive PATH``
and ``--rules-archive PATH`` to the same command. The same checksums apply.

Now follow :doc:`../tutorials/first-invoice` or assign staff permissions using
:doc:`permissions`. Use your project's normal deployment process for database
backups, authentication, and serving Django.

For CII and PDF/A-3b with embedded invoice XML, follow :doc:`output-formats`.
