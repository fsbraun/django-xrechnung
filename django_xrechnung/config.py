"""Runtime configuration; Django settings override pyproject.toml values."""

import copy
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

try:
    import tomllib
except ImportError:
    import tomli as tomllib

LEGACY_KEYS = frozenset(
    {
        "XML_VALIDATION",
        "CURRENCY",
        "DEFAULT_TAX_RATE",
        "REQUIRE_TAX_ID",
        "ALLOW_NEGATIVE_AMOUNTS",
        "XML_NAMESPACE",
        "DATE_FORMAT",
        "DECIMAL_PLACES",
        "MAX_INVOICE_NUMBER_LENGTH",
    }
)


class XRechnungConfig:
    DEFAULT_CONFIG = {
        "PAGINATION_SIZE": 20,
        "KOSIT_HOME": "",
        "KOSIT_URL": "",
        "VALIDATOR_BACKEND": "auto",
        "JAVA_BIN": "java",
        "VALIDATOR_TIMEOUT": 60,
        "SELLER_DEFAULTS": {},
        "INBOUND_LIMITS": {},
        "VALIDATION_LIMITS": {},
        "PDFA_CHECK": "auto",
        "VERAPDF_JAR": "",
        "ARTIFACTS": {},
        "SIGNING": {},
        # Opt-in VAT ID check: a dotted path such as
        # "django_xrechnung.vies.check_vat_id". Empty means no check is offered.
        "VAT_ID_CHECK": "",
        # Refuse reverse-charge and intra-community invoices until the buyer VAT
        # ID has been checked.
        "REQUIRE_VAT_ID_CHECK": False,
        # The host's django_xrechnung.peppol.Transport, as a dotted path. The app
        # never sends on its own; see docs/how-to/peppol.rst.
        "PEPPOL_TRANSPORT": "",
    }

    def __init__(self):
        self._cache = None

    def get(self, key, default=None):
        return self.snapshot().get(key, default)

    def path(self):
        """``BASE_DIR / "pyproject.toml"``, or the working directory without BASE_DIR."""
        return Path(getattr(settings, "BASE_DIR", Path.cwd())) / "pyproject.toml"

    def _project_values(self, path):
        """Parse the file once per (path, size, mtime); Django settings stay live."""
        try:
            if not path.is_file():
                return {}
            stat = path.stat()
        except OSError as exc:
            raise ImproperlyConfigured(
                f"Cannot read XRechnung configuration: {path}"
            ) from exc
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if self._cache is None or self._cache[0] != key:
            try:
                with path.open("rb") as stream:
                    document = tomllib.load(stream)
            except (OSError, ValueError) as exc:
                raise ImproperlyConfigured(
                    f"Cannot read XRechnung configuration: {path}"
                ) from exc
            self._cache = (key, document.get("tool", {}).get("django-xrechnung", {}))
        # Hand out an independent copy so one snapshot cannot alter another.
        return copy.deepcopy(self._cache[1])

    def snapshot(self):
        values = copy.deepcopy(self.DEFAULT_CONFIG)
        values.update(self._project_values(self.path()))
        values.update(getattr(settings, "DJANGO_XRECHNUNG", {}))
        removed = set(values) & LEGACY_KEYS
        if removed:
            raise ImproperlyConfigured(
                "Unsupported legacy XRechnung settings: "
                + ", ".join(sorted(removed))
                + ". Validation is mandatory; invoice codes and currency are model fields."
            )
        return values


config = XRechnungConfig()
