"""Settings that put this app's tables in a database of their own.

A host with its own routing is the case the plan asks about: everything the app
owns has to land together, because an invoice, its lines, its counter and its
evidence are one transaction's worth of state and cannot be split across
databases without pretending a distributed transaction exists.
"""

from tests.settings import *  # noqa: F403

INVOICE_DATABASE = "invoices"

DATABASES = {  # noqa: F405
    "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
    INVOICE_DATABASE: {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
}

DATABASE_ROUTERS = ["tests.settings_routed.InvoiceRouter"]

# Routed together with the app: the owner foreign key points at the user model, and
# a foreign key cannot span databases. Co-locating them is what makes the routed
# configuration a supported one rather than a broken one.
ROUTED_APPS = {"django_xrechnung", "auth", "contenttypes"}


class InvoiceRouter:
    """Send this app, and what it points at, to the invoice database."""

    def db_for_read(self, model, **hints):
        return INVOICE_DATABASE if model._meta.app_label in ROUTED_APPS else None

    db_for_write = db_for_read

    def allow_relation(self, obj1, obj2, **hints):
        labels = {obj1._meta.app_label, obj2._meta.app_label}
        if labels <= ROUTED_APPS:
            return True
        return None

    def allow_migrate(self, db, app_label, **hints):
        if app_label in ROUTED_APPS:
            return db == INVOICE_DATABASE
        return db == "default"
