# Runnable invoice example

A local Django project using the installed `django-xrechnung` package. It shares
its fictional invoice fixture with the [first-invoice tutorial](../docs/tutorials/first-invoice.rst).
You need an existing active superuser in the example database; no account or
password is created by the fixture command.

See the [example guide](../docs/how-to/example-project.rst) for environment setup,
migrations, and document generation. The app uses a local SQLite database and is
intended for development. The secret comes from `DJANGO_SECRET_KEY`; local data
and exports default to the ignored `example/var/` directory.

After generating an invoice, run `python example/manage.py receive_demo_invoice
--owner admin` with your existing superuser login. It demonstrates receipt,
idempotent admission and append-only retry, and prints the admin review URL.
