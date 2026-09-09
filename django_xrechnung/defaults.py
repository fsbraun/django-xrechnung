"""Seller values copied into new invoices, never applied to existing records."""

from collections.abc import Mapping

from django.core.exceptions import ImproperlyConfigured, ValidationError

from .config import config

SELLER_DEFAULT_FIELDS = (
    "supplier_name",
    "supplier_vat_id",
    "supplier_identifier",
    "supplier_tax_id",
    "supplier_street",
    "supplier_postcode",
    "supplier_city",
    "supplier_country",
    "supplier_contact_name",
    "supplier_contact_phone",
    "supplier_contact_email",
    "supplier_endpoint",
    "supplier_endpoint_scheme",
    "payment_means_code",
    "payment_account",
    "payment_account_name",
    "payment_terms",
)


def get_seller_defaults():
    """Return an independent, field-validated copy of the configured defaults."""
    from .models import XRechnungInvoice

    configured = config.get("SELLER_DEFAULTS")
    if not isinstance(configured, Mapping):
        raise ImproperlyConfigured(
            "SELLER_DEFAULTS must be a mapping of invoice field names to strings."
        )
    defaults = dict(configured)
    for name, value in defaults.items():
        if name not in SELLER_DEFAULT_FIELDS:
            raise ImproperlyConfigured(f"Unsupported SELLER_DEFAULTS field: {name}")
        if not isinstance(value, str):
            raise ImproperlyConfigured(f"SELLER_DEFAULTS.{name} must be a string.")
        try:
            XRechnungInvoice._meta.get_field(name).clean(value, None)
        except ValidationError as exc:
            raise ImproperlyConfigured(
                f"Invalid SELLER_DEFAULTS.{name}: {'; '.join(exc.messages)}"
            ) from exc
    return defaults
