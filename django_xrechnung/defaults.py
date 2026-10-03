"""Seller values copied into new invoices, never applied to existing records."""

from collections.abc import Mapping

from django.core.exceptions import ImproperlyConfigured, ValidationError

from .codelists import endpoint_error
from .config import config
from .seller_models import PROFILE_FIELDS

# Defined from the profile's own list so the two cannot drift apart.
SELLER_DEFAULT_FIELDS = PROFILE_FIELDS


def get_seller_defaults(seller=None):
    """Return an independent, field-validated copy of the values a draft inherits.

    A seller profile wins when one is given; otherwise the ``SELLER_DEFAULTS``
    setting is used, which is what a single-seller installation has always relied
    on and which keeps working untouched.
    """
    if seller is not None:
        return seller.draft_defaults()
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
    # Whether the address is valid depends on its scheme, which no single field
    # can check on its own.
    if defaults.get("supplier_endpoint"):
        message = endpoint_error(
            defaults.get("supplier_endpoint_scheme", "EM"),
            defaults["supplier_endpoint"],
        )
        if message:
            raise ImproperlyConfigured(f"Invalid SELLER_DEFAULTS.supplier_endpoint: {message}")
    return defaults
