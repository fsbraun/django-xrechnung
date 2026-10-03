Install in a Django project
===========================

Requirements
------------

See the Python and Django version badges in the
`README <https://codeberg.org/fsbraun/django-xrechnung#readme>`_ for published
release compatibility. For a source installation, ``pyproject.toml`` declares
the dependencies that pip resolves.

The application host needs Linux or macOS, Java 11+ for KoSIT, and Pango 1.44+
with fonts for WeasyPrint 70. Use Java 21 for hybrid output. Windows is not
supported: validation runs in bounded child processes that rely on POSIX process
groups. On Debian/Ubuntu, install the PDF dependencies:

.. code-block:: console

   sudo apt-get install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core

On macOS, ``brew install pango`` provides them. If WeasyPrint cannot find the
libraries, set ``DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib``.

For other platforms, follow the `WeasyPrint installation instructions
<https://doc.courtbouillon.org/weasyprint/stable/first_steps.html>`_.

Install and wire up the app
---------------------------

With Git installed and your project's virtual environment active, install from
PyPI:

.. code-block:: console

   python -m pip install django-xrechnung

.. admonition:: Installing the development version
   :class: note

   The examples in these pages describe the version this documentation was built
   from. To follow unreleased work on ``main`` instead, install from Codeberg —
   this needs Git, and its APIs may change before release:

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

Verify the installation
-----------------------

One command checks everything issuing an invoice needs, so a missing Java runtime or
a WeasyPrint without Pango is reported here instead of when someone finalizes:

.. code-block:: console

   python manage.py xrechnung_doctor

It reports the configuration, Java, the validator installation and its prepared
scenarios, PDF rendering, and the optional extras, and exits non-zero if anything
required is missing. ``--skip-pdf`` leaves out the WeasyPrint import, which is the
slow part. ``manage.py check`` additionally reports the cheap parts of this on every
command: an unset ``KOSIT_HOME`` is a warning, because drafting works without it,
while a configured-but-broken path is an error.

Optional: validate through one long-lived validator
---------------------------------------------------

By default every validation starts a JVM, which compiles the scenario rules before
it reads the document. KoSIT can instead run as a local HTTP daemon that compiles
them once at startup. Measured on one machine, a document then takes well under a
second instead of several seconds.

Start it from the configuration this package prepares, so the daemon applies the
same pinned rules on every route:

.. code-block:: python

   # Print the configuration and repository to start the daemon with.
   from django_xrechnung.inbound_profiles import merged_scenarios
   from django_xrechnung.validation import validator_home

   scenarios = merged_scenarios(validator_home())
   print(scenarios.config, scenarios.repository)

.. code-block:: console

   java -jar /absolute/path/to/kosit/validator-1.6.3-standalone.jar \
       -s <config> -r <repository> -D -H 127.0.0.1 -P 8081 --disable-gui

Then point the app at it:

.. code-block:: python

   DJANGO_XRECHNUNG = {
       "KOSIT_HOME": "/absolute/path/to/kosit",
       "KOSIT_URL": "http://127.0.0.1:8081",
   }

``merged_scenarios`` writes into a temporary directory that exists only while the
process that created it runs, so copy it somewhere durable for a supervised daemon.

Bind the daemon to the loopback interface only: it validates whatever is posted to
it, and anything that can reach it can have documents validated. Invoice data still
never leaves the host. ``KOSIT_HOME`` remains required, because the installation is
what the stored evidence attests and what the configuration is built from.

Before the first document, the app checks ``/server/health`` once and refuses to
continue unless the daemon reports the pinned validator version. A verdict is still
read from the returned report, and a status that disagrees with it is treated as a
validator failure rather than resolved in the invoice's favour. An unreachable
daemon is reported as unavailable, never as a rejection. The daemon does not verify
the installation on each document the way the command line does, and it serves every
document from one process, so keep one instance for documents you issue and a
separate one, with a restart policy, for documents you receive from others.

Now follow :doc:`../tutorials/first-invoice` or assign staff permissions using
:doc:`permissions`. Use your project's normal deployment process for database
backups, authentication, and serving Django.

For CII and PDF/A-3b with embedded invoice XML, follow :doc:`output-formats`.
