"""Create one seller profile from SELLER_DEFAULTS, if the setting is in use.

Deliberately conservative about what it touches. It creates a profile so a
single-seller installation has one to select, and stops there: existing invoices
keep ``seller`` empty and must be mapped to a legal entity explicitly.

Assigning them here would mean asserting that every invoice already in the
database was issued by whoever the deployment's settings name *today*. That is a
guess about the past, and on an installation that changed its settings, or that
billed for more than one entity through one deployment, it would be wrong — and
wrong in a way nobody would notice until an audit. An empty seller is visibly
unmapped; a confidently wrong one is not.
"""

from django.db import migrations

from django_xrechnung.seller_models import PROFILE_FIELDS


def create_profile_from_settings(apps, schema_editor):
    from django.conf import settings

    configured = (getattr(settings, "DJANGO_XRECHNUNG", None) or {}).get(
        "SELLER_DEFAULTS"
    ) or {}
    # Without a supplier name there is nothing to identify the seller by, and a
    # profile that cannot issue an invoice is not worth creating.
    if not configured.get("supplier_name"):
        return

    SellerProfile = apps.get_model("django_xrechnung", "SellerProfile")
    values = {
        name: configured[name] for name in PROFILE_FIELDS if name in configured
    }
    SellerProfile.objects.get_or_create(
        name=configured["supplier_name"], defaults=values
    )


def remove_profile(apps, schema_editor):
    """Reverse only the profile this migration would have created, and only if unused."""
    from django.conf import settings

    configured = (getattr(settings, "DJANGO_XRECHNUNG", None) or {}).get(
        "SELLER_DEFAULTS"
    ) or {}
    name = configured.get("supplier_name")
    if not name:
        return
    SellerProfile = apps.get_model("django_xrechnung", "SellerProfile")
    SellerProfile.objects.filter(
        name=name, invoices__isnull=True, inboxes__isnull=True
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("django_xrechnung", "0013_sellerprofile_inbox_seller_xrechnunginvoice_seller_and_more"),
    ]

    operations = [
        migrations.RunPython(create_profile_from_settings, remove_profile),
    ]
