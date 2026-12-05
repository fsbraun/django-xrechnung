Install in a Django project
===========================

Requirements
------------

See the Python and Django version badges in the
`README <https://codeberg.org/fsbraun/django-xrechnung#readme>`_ for published
release compatibility. For a source installation, ``pyproject.toml`` declares
the dependencies that pip resolves.

The application host needs Linux or macOS, Java 11+ for KoSIT, and Pango 1.44+
with fonts for WeasyPrint 70. Java is not needed
when you :ref:`validate without it <validate-without-java>`; hybrid PDFs need it
(Java 21) only if you add the optional veraPDF check. Windows is not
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
To install from previously downloaded archives, pass ``--validator-archive PATH``,
``--rules-archive PATH`` and ``--peppol-archive PATH`` to the same command. The
same checksums apply. The Peppol archive is KoSIT's configuration for Peppol BIS
Billing 3.0, installed into ``peppol/``; see :doc:`peppol`.

.. _validate-without-java:

Optional: validate without Java
-------------------------------

The KoSIT validator checks a document against an XML schema and compiled
Schematron stylesheets, then derives its verdict with a report stylesheet. All of
those ship in the rules bundle, so they can run without the validator. Install the
extra, which brings `SaxonC-HE <https://pypi.org/project/saxonche/>`_, and install
the rules alone:

.. code-block:: console

   python -m pip install 'django-xrechnung[validator]'
   python -m django_xrechnung.kosit /absolute/path/to/rules --rules-only

.. code-block:: python

   DJANGO_XRECHNUNG = {
       "KOSIT_HOME": "/absolute/path/to/rules",
   }

``VALIDATOR_BACKEND`` chooses what runs the rules:

``"auto"`` (default)
    KoSIT where ``KOSIT_HOME`` holds the validator or ``KOSIT_URL`` is set, so an
    existing installation validates exactly as before. The Java-free backend where
    ``KOSIT_HOME`` holds the rules alone.

``"kosit"``
    Always the KoSIT validator, on Java.

``"python"``
    Always the Java-free backend, also with a full installation. ``KOSIT_URL`` and
    ``JAVA_BIN`` are then not used for XML validation.

A backend that cannot run leaves the invoice unissued; one is never substituted for
the other.

What is the same on both backends: the pinned and checksummed schemas, Schematron
stylesheets and report stylesheet; the scenario configuration, including the
severity overrides each scenario declares; the report format; and the bounded child
process each document is validated in. The test suite validates its corpus on both
and requires identical verdicts and rule messages.

What differs, and what you should weigh:

- The engine. SaxonC-HE runs the stylesheets and libxml2 checks the schema, where
  KoSIT uses Saxon-HE and Xerces on the JVM. An issued invoice was then validated
  against the official KoSIT rule set, but not by the KoSIT validator. Its stored
  ``validator_version``, evidence and report all name the engine that judged it.
- Schema error messages are worded by libxml2. Rule identifiers and messages from
  the Schematron rules are identical.
- SaxonC-HE is a native library of roughly 100 MB with binary wheels only. If your
  platform has no wheel, use KoSIT.
- A document takes about a second, and there is no daemon mode.
- On Linux, validating a received document limits the process to 1 GiB of
  memory, where the KoSIT JVM is limited by ``-Xmx512m``. macOS applies no such
  limit; the time, output and file-size bounds hold on both.

Factur-X hybrid output needs no Java either: by default it is issued on structural
checks written in Python. Checking every PDF with veraPDF is optional and does need
Java, on either backend; see :ref:`pdfa-check`.

Verify the installation
-----------------------

One command checks everything issuing an invoice needs, so a missing Java runtime or
a WeasyPrint without Pango is reported here instead of when someone finalizes:

.. code-block:: console

   python manage.py xrechnung_doctor

It reports the configuration, the validator backend, Java where that backend needs
it, the validator installation and its prepared scenarios, PDF rendering, and the optional extras, and exits non-zero if anything
required is missing. ``--skip-pdf`` leaves out the WeasyPrint import, which is the
slow part. ``manage.py check`` additionally reports the cheap parts of this on every
command: an unset ``KOSIT_HOME`` is a warning, because drafting works without it,
while a configured-but-broken path is an error.

Optional: validate through one long-lived validator
---------------------------------------------------

By default the KoSIT backend starts a JVM for every validation, which compiles the
scenario rules before it reads the document. KoSIT can instead run as a local HTTP daemon that compiles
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
