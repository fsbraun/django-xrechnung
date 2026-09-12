from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class DjangoXrechnungConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "django_xrechnung"
    verbose_name = _("Django XRechnung")

    def ready(self):
        """Register the configuration checks once the app registry is populated."""
        from . import checks  # noqa: F401
