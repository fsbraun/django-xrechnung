Create your first invoice
=========================

In this tutorial you will create a fictional invoice with two VAT rates, validate
it, and save its XML and PDF. Use a disposable development database. The example
identifiers and bank details are demonstration data, not instructions for payment.

Prepare a Django project
------------------------

First complete :doc:`../how-to/install`, including the validator setup and
migrations. Create a superuser if you do not already have a development account:

.. code-block:: console

   python manage.py createsuperuser

Download :download:`first_invoice.py <../examples/first_invoice.py>` to the directory
containing ``manage.py``. This script selects a superuser as the invoice owner.
Read through it before running it: seller and buyer details identify the parties;
the service date describes the supplied service; each line specifies its own VAT.

.. literalinclude:: ../examples/first_invoice.py
   :language: python

Create and finalize
-------------------

Run the example once in Django's configured environment:

.. code-block:: console

   python manage.py shell < first_invoice.py

You should see ``finalized 226.00`` and find ``INV-DEMO-001.xml`` and
``INV-DEMO-001.pdf`` in your working directory. The net amount is EUR 100.00
at 19% plus EUR 100.00 at 7%, giving a payable amount of EUR 226.00.

The XML has passed the pinned KoSIT rules. Open the PDF to see both lines and their
separate VAT totals. The generated documents also remain stored on the invoice;
you do not need these exported files to download them again.

Review the result in the browser
--------------------------------

Run ``python manage.py runserver``, log in at ``/admin/``, then visit
``/xrechnung/``. Open the invoice and download its XML and PDF. It is finalized,
so its values and lines are now read-only.

To repeat the tutorial, choose a new invoice number and output filenames.
Invoice numbers are unique and finalized invoices cannot be deleted through the
supported API. See :doc:`../explanation/lifecycle` for why issuance is a separate
step, and :doc:`../how-to/seller-defaults` to avoid repeating seller details.
