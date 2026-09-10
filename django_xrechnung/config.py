"""Runtime configuration; Django settings override pyproject.toml values."""

from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

try:
    import tomllib
except ImportError:
    import tomli as tomllib


class XRechnungConfig:
    DEFAULT_CONFIG = {
        "PAGINATION_SIZE": 20,
        "KOSIT_HOME": "",
        "JAVA_BIN": "java",
        "VALIDATOR_TIMEOUT": 60,
        "SELLER_DEFAULTS": {},
        "INBOUND_LIMITS": {},
        "VALIDATION_LIMITS": {},
        "VERAPDF_JAR": "",
    }

    def get(self, key, default=None):
        return self.snapshot().get(key, default)

    def snapshot(self):
        values = self.DEFAULT_CONFIG.copy()
        path = Path(getattr(settings, "BASE_DIR", Path.cwd())) / "pyproject.toml"
        if path.is_file():
            try:
                with path.open("rb") as stream:
                    values.update(
                        tomllib.load(stream).get("tool", {}).get("django-xrechnung", {})
                    )
            except (OSError, ValueError) as exc:
                raise ImproperlyConfigured(
                    f"Cannot read XRechnung configuration: {path}"
                ) from exc
        values.update(getattr(settings, "DJANGO_XRECHNUNG", {}))
        removed = set(values) & {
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
        if removed:
            raise ImproperlyConfigured(
                "Unsupported legacy XRechnung settings: "
                + ", ".join(sorted(removed))
                + ". Validation is mandatory; invoice codes and currency are model fields."
            )
        return values


config = XRechnungConfig()
