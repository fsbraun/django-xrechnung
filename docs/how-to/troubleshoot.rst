Resolve finalization failures
=============================

Missing or unsupported invoice data
-----------------------------------

Read the field errors on the review page, correct the draft, save it, and retry.
Check the service date, buyer reference, both electronic addresses, seller contact,
tax identifiers, and due date or payment terms. Consult
:doc:`../reference/supported-invoices` for supported codes. Do not use invented
recipient identifiers to get past a validation error.

KoSIT rejection
---------------

Business-rule failures raise Django ``ValidationError`` with rule identifiers.
Use those identifiers to inspect the affected invoice fields. A successful report
is stored in ``invoice.validation_report``. You can validate an exported XML file
directly with the installed rules:

.. code-block:: console

   java -jar /path/to/kosit/validator-1.6.3-standalone.jar \
     -s /path/to/kosit/scenarios.xml -r /path/to/kosit \
     -o /tmp invoice.xml

Without Java, the :ref:`Java-free backend <validate-without-java>` takes the same
arguments and writes the same report:

.. code-block:: console

   python -m django_xrechnung.schematron \
     -s /path/to/kosit/scenarios.xml -r /path/to/kosit \
     -o /tmp invoice.xml

Validator unavailable
---------------------

Check ``KOSIT_HOME``, the application's read permissions, and ``JAVA_BIN``. Run
``java -version`` as the application user. The runtime verifies the installation
manifest; if files changed, reinstall the pinned tooling into a new directory
and update the setting. Check ``VALIDATOR_TIMEOUT`` if validation times out.
``python manage.py xrechnung_doctor`` shows which backend is selected; on the
Java-free one it also loads SaxonC-HE and reports a library that does not start.

PDF unavailable
---------------

Install the native Pango libraries and fonts from :doc:`install` in the environment
that runs Django. An installed Python package alone does not supply these system
dependencies. Inspect a custom template if rendering fails after a layout change.

Download or access failures
---------------------------

HTTP 409 means the invoice is still a draft. HTTP 404 may mean it belongs to
another user; check ownership and :doc:`permissions`. API 401 means login is
required, while 403 means a model permission is missing. A CSRF-protected
finalization request must use POST with a valid CSRF token.

A failed finalization does not publish partial documents. Correct the cause and
retry the saved draft.
