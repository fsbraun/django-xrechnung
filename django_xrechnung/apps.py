from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class DjangoXrechnungConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "django_xrechnung"
    verbose_name = _("Django XRechnung")

    def ready(self):
        """
        Perform initialization tasks when Django starts.
        This method is called when the app is ready.
        """
        # Import signal handlers or perform other initialization
        pass
