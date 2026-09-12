"""Report configuration errors from ``manage.py check`` instead of at issuance.

Every probe here raises ``ImproperlyConfigured`` when used at runtime. Running
them once at startup turns an operator mistake into a startup error rather than
a server error during finalization or receipt admission.
"""

from types import SimpleNamespace

from django.core.checks import Error, Warning, register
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
        ("django_xrechnung.E008", "ARTIFACTS", lambda _: check_artifacts()),
    ]:
        try:
            probe(settings)
        except ImproperlyConfigured as exc:
            errors.append(Error(str(exc), obj=hint, id=identifier))
    return errors


def check_artifacts():
    """Resolve the artifact storage and both path patterns, as a write would.

    The fields resolve their storage when a document is written, so a mistake here
    would otherwise surface partway through finalizing an invoice, after the
    validator has run and the PDF has been rendered.
    """
    from datetime import date

    from . import artifacts

    options = artifacts.settings()
    artifacts.resolve_storage()
    probe = SimpleNamespace(pk=1, invoice_number="PROBE-1", invoice_date=date.today())
    artifacts.render(options["PATTERN"], kind="invoice", name="1.xml", instance=probe)
    if options["FOLDER"]:
        artifacts.render(options["FOLDER"], kind="invoice", name="", instance=probe)


@register()
def check_environment(app_configs, **kwargs):
    """Report setup mistakes that would otherwise surface at finalization.

    Only probes that cost well under a millisecond run here, because every
    ``manage.py`` command pays for them. Importing WeasyPrint alone takes about
    1.8 seconds, so the deeper verification lives in ``manage.py xrechnung_doctor``:
    tooling that is present but broken is found there, not here.
    """
    import shutil
    from pathlib import Path
    from urllib.parse import urlsplit

    from .config import config

    try:
        settings = config.snapshot()
    except ImproperlyConfigured:
        return []  # already reported as E001
    messages = []

    home = settings.get("KOSIT_HOME", "")
    if not home:
        messages.append(
            Warning(
                "KOSIT_HOME is not configured; invoices can be drafted but not issued.",
                hint="Run python -m django_xrechnung.kosit DIRECTORY, then set "
                "DJANGO_XRECHNUNG['KOSIT_HOME'].",
                obj="KOSIT_HOME",
                id="django_xrechnung.W001",
            )
        )
    elif not (Path(home) / "manifest.json").is_file():
        messages.append(
            Error(
                f"KOSIT_HOME does not contain a validator installation: {home}",
                hint="Install it with python -m django_xrechnung.kosit DIRECTORY; the "
                "directory must hold the manifest.json that installer writes.",
                obj="KOSIT_HOME",
                id="django_xrechnung.E005",
            )
        )

    java = settings.get("JAVA_BIN", "java")
    if not shutil.which(java) and not Path(java).is_file():
        messages.append(
            Warning(
                f"JAVA_BIN is not on PATH and is not a file: {java}",
                hint="The validator needs a Java runtime. Install one or set "
                "DJANGO_XRECHNUNG['JAVA_BIN'] to its absolute path.",
                obj="JAVA_BIN",
                id="django_xrechnung.W002",
            )
        )

    jar = settings.get("VERAPDF_JAR", "")
    if jar and not Path(jar).is_file():
        messages.append(
            Error(
                f"VERAPDF_JAR is not a file: {jar}",
                hint="Install it with python -m django_xrechnung.verapdf DIRECTORY. "
                "Only Factur-X hybrid output needs it; leave it empty otherwise.",
                obj="VERAPDF_JAR",
                id="django_xrechnung.E006",
            )
        )

    url = settings.get("KOSIT_URL", "")
    if url and urlsplit(url).scheme not in {"http", "https"}:
        messages.append(
            Error(
                f"KOSIT_URL must be an http(s) URL: {url}",
                obj="KOSIT_URL",
                id="django_xrechnung.E007",
            )
        )
    return messages
