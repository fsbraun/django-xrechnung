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
        ("django_xrechnung.E009", "SIGNING", check_signing),
    ]:
        try:
            probe(settings)
        except ImproperlyConfigured as exc:
            errors.append(Error(str(exc), obj=hint, id=identifier))
    return errors


def check_signing(settings):
    """Load the signer as finalization would: package, key, password, validity."""
    from .signing import get_signer

    get_signer(settings)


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
    from importlib.util import find_spec
    from pathlib import Path
    from urllib.parse import urlsplit

    from .config import config
    from .hybrid import PDFA_CHECKS
    from .kosit import JAR_NAME
    from .kosit_runner import BACKENDS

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
                hint="Run python -m django_xrechnung.kosit DIRECTORY (add "
                "--rules-only to validate without Java), then set "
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

    backend = settings.get("VALIDATOR_BACKEND") or "auto"
    if backend not in BACKENDS:
        messages.append(
            Error(
                f"VALIDATOR_BACKEND names no validator backend: {backend}",
                hint="Use one of: " + ", ".join(BACKENDS) + ".",
                obj="VALIDATOR_BACKEND",
                id="django_xrechnung.E009",
            )
        )
    elif backend == "auto":
        # A rules-only installation selects the Java-free backend. Reading the
        # manifest is too slow for every manage.py command, so the jar's presence
        # stands in for it; xrechnung_doctor verifies the installation properly.
        # A path that holds no installation at all is reported above and says
        # nothing about the backend, so it keeps the default.
        rules_only = (
            home
            and not settings.get("KOSIT_URL")
            and (Path(home) / "manifest.json").is_file()
            and not (Path(home) / JAR_NAME).is_file()
        )
        backend = "python" if rules_only else "kosit"

    jar = settings.get("VERAPDF_JAR", "")
    pdfa = settings.get("PDFA_CHECK") or "auto"
    if pdfa not in PDFA_CHECKS:
        messages.append(
            Error(
                f"PDFA_CHECK names no PDF/A check: {pdfa}",
                hint="Use one of: " + ", ".join(PDFA_CHECKS) + ".",
                obj="PDFA_CHECK",
                id="django_xrechnung.E010",
            )
        )
    elif pdfa == "verapdf" and not jar:
        messages.append(
            Error(
                "PDFA_CHECK is verapdf, but VERAPDF_JAR is not configured; "
                "Factur-X hybrid invoices cannot be issued.",
                hint="Install it with python -m django_xrechnung.verapdf DIRECTORY and "
                "set DJANGO_XRECHNUNG['VERAPDF_JAR'], or set PDFA_CHECK to structural.",
                obj="PDFA_CHECK",
                id="django_xrechnung.E011",
            )
        )
    uses_verapdf = pdfa == "verapdf" or (pdfa == "auto" and jar)

    java = settings.get("JAVA_BIN", "java")
    needs_java = backend == "kosit" or uses_verapdf
    if needs_java and not shutil.which(java) and not Path(java).is_file():
        messages.append(
            Warning(
                f"JAVA_BIN is not on PATH and is not a file: {java}",
                hint="The KoSIT validator and veraPDF need a Java runtime. Install "
                "one, set DJANGO_XRECHNUNG['JAVA_BIN'] to its absolute path, or use "
                "the Java-free backend: see VALIDATOR_BACKEND.",
                obj="JAVA_BIN",
                id="django_xrechnung.W002",
            )
        )
    if backend == "python" and find_spec("saxonche") is None:
        messages.append(
            Warning(
                "The Java-free validator backend is selected, but SaxonC-HE is not "
                "installed; invoices can be drafted but not issued.",
                hint="Install it with: pip install 'django-xrechnung[validator]'",
                obj="VALIDATOR_BACKEND",
                id="django_xrechnung.W003",
            )
        )

    if jar and uses_verapdf and not Path(jar).is_file():
        messages.append(
            Error(
                f"VERAPDF_JAR is not a file: {jar}",
                hint="Install it with python -m django_xrechnung.verapdf DIRECTORY. "
                "It is optional: leave it empty to issue Factur-X hybrid output on "
                "the structural checks alone.",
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
