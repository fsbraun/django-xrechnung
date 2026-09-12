Create your first invoice
=========================

In this tutorial you will create a fictional invoice with two VAT rates, validate
it, and save its XML and PDF. Use a disposable development database. The example
identifiers and bank details are demonstration data, not instructions for payment.

Install into your Django project
--------------------------------

You need a development Django project with a superuser account. Activate the
project's virtual environment and install the app from Codeberg. Git must be
installed for pip to fetch the repository:

.. code-block:: console

   python -m pip install git+https://codeberg.org/fsbraun/django-xrechnung.git

In your project's ``settings.py``, add the app to the existing ``INSTALLED_APPS``
list. Keep Django's admin, authentication, sessions, messages, CSRF middleware,
and template configuration enabled:

.. code-block:: python

   INSTALLED_APPS += ["django_xrechnung"]
   LOGIN_URL = "/admin/login/"

Add the app's URLs to your project's ``urls.py``, keeping the admin route:

.. code-block:: python

   from django.contrib import admin
   from django.urls import include, path

   urlpatterns = [
       path("admin/", admin.site.urls),
       path("xrechnung/", include("django_xrechnung.urls")),
   ]

From the directory containing ``manage.py``, apply the migrations:

.. code-block:: console

   python manage.py migrate

Set up document generation
--------------------------

Install Java and the native WeasyPrint libraries and fonts described in
:doc:`../how-to/install`. Install the pinned KoSIT validator into a new directory:

.. code-block:: console

   python -m django_xrechnung.kosit /absolute/path/to/kosit

Use that same absolute path in your project's ``settings.py``:

.. code-block:: python

   DJANGO_XRECHNUNG = {
       "KOSIT_HOME": "/absolute/path/to/kosit",
       "JAVA_BIN": "java",
       "VALIDATOR_TIMEOUT": 60,
   }

Prepare the example
-------------------

Download :download:`first_invoice.py <../../example/demo/first_invoice.py>` to the
directory containing ``manage.py``. This is the same fixture used by the
:doc:`runnable example project <../how-to/example-project>`. You pass an existing
superuser as the invoice owner.
Read through it before running it: seller and buyer details identify the parties;
the service date describes the supplied service; each line specifies its own VAT.

.. literalinclude:: ../../example/demo/first_invoice.py
   :language: python

Create and finalize
-------------------

Open Django's shell, then call the fixture with your existing superuser. Replace
``admin`` with the correct login for your project:

.. code-block:: console

   python manage.py shell

.. code-block:: python

   from pathlib import Path
   from django.contrib.auth import get_user_model
   from django_xrechnung.artifacts import read_artifact
   from first_invoice import create_demo_invoice

   User = get_user_model()
   owner = User.objects.get(**{User.USERNAME_FIELD: "admin"})
   invoice = create_demo_invoice(owner)
   Path("INV-DEMO-001.xml").write_bytes(read_artifact(invoice.xml))
   Path("INV-DEMO-001.pdf").write_bytes(read_artifact(invoice.pdf))
   print(invoice.status, invoice.total_amount)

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

To repeat the tutorial, pass a new ``invoice_number`` to ``create_demo_invoice()``
and choose new output filenames.
Invoice numbers are unique and finalized invoices cannot be deleted through the
supported API. See :doc:`../explanation/lifecycle` for why issuance is a separate
step, and :doc:`../how-to/seller-defaults` to avoid repeating seller details.
