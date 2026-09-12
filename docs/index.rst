django-xrechnung
================

Create invoice drafts in Django, validate XRechnung XML with a local KoSIT
validator, and store a printable WeasyPrint PDF alongside the validated XML.
The app includes Django admin integration, ownership checks, and document downloads.

Start with the tutorial to issue a fictional invoice, or choose a guide for your
current task. These docs follow `Diátaxis <https://diataxis.fr/>`_: learning,
solving a problem, looking up facts, and understanding the design.

.. toctree::
   :maxdepth: 2
   :caption: Tutorials — learn by doing

   tutorials/first-invoice

.. toctree::
   :maxdepth: 2
   :caption: How-to guides — accomplish a task

   how-to/install
   how-to/example-project
   how-to/vat-categories
   how-to/adjustments
   how-to/seller-defaults
   how-to/permissions
   how-to/output-formats
   how-to/customize-pdf
   how-to/troubleshoot
   how-to/upgrade
   how-to/receive-documents
   how-to/retention

.. toctree::
   :maxdepth: 2
   :caption: Reference — look up details

   reference/releases
   reference/configuration
   reference/python-api
   reference/http-api
   reference/supported-invoices
   reference/receipts

.. toctree::
   :maxdepth: 2
   :caption: Explanation — understand the design

   explanation/lifecycle
   explanation/calculations

The project is currently alpha. Check :doc:`reference/supported-invoices` before
integrating a new invoicing scenario. Source code and issue tracking are on
`Codeberg <https://codeberg.org/fsbraun/django-xrechnung>`_.
