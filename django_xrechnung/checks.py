"""Report configuration errors from ``manage.py check`` instead of at issuance.

Every probe here raises ``ImproperlyConfigured`` when used at runtime. Running
them once at startup turns an operator mistake into a startup error rather than
a server error during finalization or receipt admission.
"""

from django.core.checks import Error, register
from django.core.exceptions import ImproperlyConfigured


@register()
def check_configuration(app_configs, **kwargs):
    from .config import config
    from .defaults import get_seller_defaults
    from .inbound import inbound_limits
    from .validation import validation_limits

    try:
        settings = config.snapshot()
    except ImproperlyConfigured as exc:
        return [Error(str(exc), obj="DJANGO_XRECHNUNG", id="django_xrechnung.E001")]
    errors = []
    for identifier, hint, probe in [
        ("django_xrechnung.E002", "VALIDATION_LIMITS", validation_limits),
        ("django_xrechnung.E003", "INBOUND_LIMITS", inbound_limits),
        ("django_xrechnung.E004", "SELLER_DEFAULTS", lambda _: get_seller_defaults()),
    ]:
        try:
            probe(settings)
        except ImproperlyConfigured as exc:
            errors.append(Error(str(exc), obj=hint, id=identifier))
    return errors
