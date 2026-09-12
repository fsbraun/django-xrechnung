django-xrechnung
================

Create invoice drafts in Django, validate the XRechnung XML against a local KoSIT
validator, and keep the validated XML beside a printable WeasyPrint PDF. Received
invoices are admitted, validated and retained the same way. Nothing leaves your
infrastructure: the validator runs on your host.

.. code-block:: console

   python -m pip install django-xrechnung

These docs follow `Diátaxis <https://diataxis.fr/>`_, which separates learning from
solving a problem, looking something up, and understanding why.

Choose your path
----------------

.. grid:: 2
   :gutter: 3

   .. grid-item-card:: 🚀 Tutorials
      :link: tutorials
      :link-type: ref

      Issue a fictional invoice end to end, from an empty project to validated
      XML and a PDF you can open.

   .. grid-item-card:: 🛠 How-to guides
      :link: how-to
      :link-type: ref

      Install the validator, choose an output format, charge the right VAT,
      receive documents, and retire them when the time comes.

   .. grid-item-card:: 📖 Reference
      :link: reference
      :link-type: ref

      Settings, model fields, Python services, HTTP endpoints, and exactly which
      invoices are supported.

   .. grid-item-card:: 🧠 Explanation
      :link: explanation
      :link-type: ref

      Why an invoice becomes immutable at finalization, and how amounts are
      calculated and reconciled.

What it does
------------

- **XRechnung 3.0.2** invoices, credit notes and corrected invoices, as UBL 2.1 or
  CII, validated by the pinned KoSIT validator before anything is stored.
- **Factur-X hybrid PDFs**: one PDF/A-3b carrying the CII invoice inside it,
  checked against veraPDF.
- **Inbound receipts**: documents you are sent are admitted immutably, inspected
  under resource limits, validated, and parsed into read-only snapshots.
- **Evidence**: every issued document records the validator version, the rules it
  was judged by, and the hashes of what was produced.

Finalization is the point of no return: once an invoice is issued, its XML, PDF and
validation report cannot be edited or deleted through the application. That is the
whole design, and :doc:`explanation/lifecycle` explains what follows from it.

Project status
--------------

The project is alpha, and this documentation describes version |release|. Check
:doc:`reference/supported-invoices` before integrating a new invoicing scenario,
and :doc:`reference/releases` for what the version number promises. Source code and
issue tracking are on `Codeberg <https://codeberg.org/fsbraun/django-xrechnung>`_.

.. toctree::
   :maxdepth: 2
   :hidden:

   tutorials/index
   how-to/index
   reference/index
   explanation/index
