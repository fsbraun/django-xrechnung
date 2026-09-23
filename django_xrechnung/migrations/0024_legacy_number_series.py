"""Put every existing numbered invoice into the legacy series.

Without this the upgrade would quietly weaken the guarantee it inherited. Invoice
numbers used to be globally unique. The new constraint is on (series,
invoice_number), and in SQL a NULL series never equals another NULL — so invoices
left unassigned would not be compared against each other at all, and two invoices
could come to share a number where previously they could not.

Assigning them to one legacy series restores exactly the old scope: unique among
themselves. It claims nothing about which legal entity issued them, which is the
separate question ``django_xrechnung.sellers`` exists to answer.
"""

from django.db import migrations

LEGACY_SERIES_CODE = "LEGACY"


def create_legacy_series(apps, schema_editor):
    Series = apps.get_model("django_xrechnung", "InvoiceNumberSeries")
    Invoice = apps.get_model("django_xrechnung", "XRechnungInvoice")
    alias = schema_editor.connection.alias

    unassigned = Invoice.objects.using(alias).filter(series__isnull=True).exclude(
        invoice_number=""
    )
    if not unassigned.exists():
        # Nothing to protect, so do not leave an empty series behind on a fresh
        # installation that has never issued anything.
        return

    series, _created = Series.objects.using(alias).get_or_create(
        seller=None,
        code=LEGACY_SERIES_CODE,
        defaults={
            "name": "Legacy and manually numbered invoices",
            "pattern": "{code}-{year}-{counter:04d}",
            "resets_yearly": True,
            "is_default": False,
        },
    )
    # update() rather than save(): these are finalized invoices whose models refuse
    # edits, and only this one link is being set.
    unassigned.update(series=series)


def unassign(apps, schema_editor):
    """Reverse by clearing the link, keeping the numbers themselves untouched."""
    Series = apps.get_model("django_xrechnung", "InvoiceNumberSeries")
    Invoice = apps.get_model("django_xrechnung", "XRechnungInvoice")
    alias = schema_editor.connection.alias

    legacy = Series.objects.using(alias).filter(
        seller=None, code=LEGACY_SERIES_CODE
    ).first()
    if legacy is None:
        return
    Invoice.objects.using(alias).filter(series=legacy).update(series=None)
    if not legacy.counters.exists():
        legacy.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("django_xrechnung", "0023_alter_xrechnunginvoice_invoice_number_and_more"),
    ]

    operations = [
        migrations.RunPython(create_legacy_series, unassign),
    ]
