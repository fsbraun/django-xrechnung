"""Invoke the pinned validator, on either backend, and read its verdict.

Two backends judge a document by the same pinned rules and the same scenario
configuration, and both write the VARL report ``assess_report`` reads:

``kosit``   the KoSIT validator itself, on Java: a process per document, or a
            running daemon when ``KOSIT_URL`` is set.
``python``  ``django_xrechnung.schematron``: the same steps without Java, run by
            libxml2 and SaxonC-HE in a process per document.

Layered below both callers: issuance (``validation.validate_generated``) and receipt
processing (``inbound_processing.process_receipt``) depend on this module, and it
depends on neither. Configuration is passed in, never read from Django settings.
"""

import json
import urllib.error
import urllib.request
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured, ValidationError
from lxml import etree

from .bounded import ProcessingFailure, python_executable
from .kosit import (
    JAR_NAME,
    RULES_VERSION,
    VALIDATOR_LABEL,
    VALIDATOR_VERSION,
    digest,
)

REPORT_NS = "http://www.xoev.de/de/validator/varl/1"
SVRL_NS = "http://purl.oclc.org/dsdl/svrl"
REPORT_NAME = "invoice-report.xml"
DAEMON_NS = "http://www.xoev.de/de/validator/framework/1/daemon"
# The daemon answers 200 for a document its scenario accepts and 406 for one it
# rejects. Anything else means it could not deliver a verdict.
DAEMON_ACCEPTED, DAEMON_REJECTED = 200, 406
BACKENDS = ("auto", "kosit", "python")
_DAEMONS = {}
_VERIFIED = {}


class ValidatorUnavailable(Exception):
    """The validator could not complete; this is not a valid invoice result."""


def validator_home(*, configured=None):
    """Return the verified installation directory.

    An installation always holds the rules. The validator jar is optional, because
    only the ``kosit`` backend runs it; ``select_backend`` reports a missing one.

    Every file in the manifest is hashed, which costs about as much as reading the
    installation, so the result is kept for the life of the process and reused until
    manifest.json changes. A file replaced in place without touching the manifest is
    therefore not noticed until the process restarts; the check exists to catch a
    wrong, partial or corrupted installation, and anything able to rewrite files
    inside the installation can rewrite the manifest with them.
    """
    if configured is None:
        from .config import config

        configured = config.get("KOSIT_HOME")
    if not configured:
        raise ValidatorUnavailable(
            "Configure KOSIT_HOME with the pinned KoSIT installation before finalizing."
        )
    home = Path(configured).resolve()
    try:
        stat = (home / "manifest.json").stat()
        fingerprint = (str(home), stat.st_size, stat.st_mtime_ns)
    except OSError as exc:
        raise ValidatorUnavailable(
            "KoSIT installation is missing or changed. Reinstall the pinned distribution."
        ) from exc
    if _VERIFIED.get(str(home), (None,))[0] == fingerprint:
        return home
    try:
        manifest = json.loads((home / "manifest.json").read_text(encoding="utf-8"))
        if manifest["version"] != VALIDATOR_LABEL:
            raise ValueError("Wrong validator version")
        files = manifest["files"]
        if "scenarios.xml" not in files:
            raise ValueError("Incomplete validator installation")
        for filename, checksum in files.items():
            path = (home / filename).resolve()
            if home not in path.parents or digest(path) != checksum:
                raise ValueError("Modified validator installation")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValidatorUnavailable(
            "KoSIT installation is missing or changed. Reinstall the pinned distribution."
        ) from exc
    _VERIFIED[str(home)] = (fingerprint, JAR_NAME in files)
    return home


def saxon_version():
    """The installed SaxonC-HE version, or None; never imports the library."""
    try:
        return version("saxonche")
    except PackageNotFoundError:
        return None


def has_validator(home):
    """Whether the installation's manifest vouches for the validator jar.

    The manifest decides, not the directory listing: a jar that was merely placed
    beside a rules-only installation was never checked against its pinned digest.
    """
    verified = _VERIFIED.get(str(home))
    if verified is not None:
        return verified[1]
    try:
        manifest = json.loads((home / "manifest.json").read_text(encoding="utf-8"))
        return JAR_NAME in manifest["files"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def configured_backend(settings):
    """The VALIDATOR_BACKEND setting, refusing a value that names no backend."""
    choice = settings.get("VALIDATOR_BACKEND") or "auto"
    if choice not in BACKENDS:
        raise ImproperlyConfigured(
            "VALIDATOR_BACKEND must be one of: " + ", ".join(BACKENDS) + "."
        )
    return choice


def select_backend(settings, home):
    """``"kosit"`` or ``"python"`` for an installation ``validator_home`` verified.

    ``auto`` keeps KoSIT wherever it is installed or a daemon is configured, so an
    existing setup validates exactly as before, and uses the Java-free backend for
    an installation that holds the rules alone. A backend that cannot run is an
    operator problem and raises ``ValidatorUnavailable``; one is never silently
    exchanged for the other, because the evidence records which one judged.
    """
    choice = configured_backend(settings)
    has_jar = has_validator(home)
    if choice == "auto":
        choice = "kosit" if has_jar or settings.get("KOSIT_URL") else "python"
    if choice == "kosit" and not has_jar and not settings.get("KOSIT_URL"):
        raise ValidatorUnavailable(
            "KOSIT_HOME holds the rules without the KoSIT validator. Reinstall "
            "without --rules-only, or set VALIDATOR_BACKEND to python."
        )
    if choice == "python" and saxon_version() is None:
        raise ValidatorUnavailable(
            "The Java-free validator needs SaxonC-HE. Install "
            "django-xrechnung[validator], or install the KoSIT validator and Java."
        )
    return choice


def backend_evidence(backend):
    """What ran the rules, for the evidence stored with every verdict."""
    if backend == "python":
        return {"backend": "python", "validator": f"SaxonC-HE {saxon_version()}"}
    return {"backend": "kosit", "validator": VALIDATOR_VERSION}


def validator_label(evidence):
    """The engine and rules behind a verdict, as stored on an issued invoice."""
    if evidence.get("backend") == "python":
        return f"{evidence['validator']}; XRechnung {RULES_VERSION}"
    return VALIDATOR_LABEL


def schematron_command(*, scenarios, repository, source, output):
    """The Java-free counterpart of ``kosit_command``, with the same contract."""
    return [
        python_executable(),
        "-m",
        "django_xrechnung.schematron",
        "-s",
        str(scenarios),
        "-r",
        str(repository),
        "-o",
        str(output),
        str(source),
    ]


def validator_command(backend, *, java, home, scenarios, repository, source, output):
    """The process that validates one document on ``backend``."""
    if backend == "python":
        return schematron_command(
            scenarios=scenarios, repository=repository, source=source, output=output
        )
    return kosit_command(
        java=java,
        home=home,
        scenarios=scenarios,
        repository=repository,
        source=source,
        output=output,
    )


def kosit_command(*, java, home, scenarios, repository, source, output):
    """The command line both callers run, however they choose to bound it."""
    return [
        str(java),
        "-Xmx512m",
        # This JVM validates one document and exits, so the C2 compiler never repays
        # its own cost: measured 5.9s to 3.8s per document. Deliberately not passed
        # to the daemon, which is long-lived and does want the full JIT.
        "-XX:TieredStopAtLevel=1",
        "-jar",
        str(home / JAR_NAME),
        "-s",
        str(scenarios),
        "-r",
        str(repository),
        "-o",
        str(output),
        str(source),
    ]


def read_report(directory, limit):
    """Read the report the validator wrote, refusing one that exceeds ``limit``."""
    report = Path(directory) / REPORT_NAME
    if not report.is_file():
        raise ProcessingFailure(
            "Validator produced no report (or exceeded its file-size limit)."
        )
    with report.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ProcessingFailure("Validation report exceeds the configured limit.")
    return content


def assess_report(report, returncode):
    try:
        root = etree.fromstring(
            report, parser=etree.XMLParser(resolve_entities=False, no_network=True)
        )
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise ValidatorUnavailable(
            "The validator returned an unreadable validation report."
        ) from exc
    accepted = root.find(f"{{{REPORT_NS}}}assessment/{{{REPORT_NS}}}accept") is not None
    failed = root.findall(f".//{{{SVRL_NS}}}failed-assert")
    errors = []
    for node in root.findall(f".//{{{REPORT_NS}}}message"):
        if node.get("level") in {"error", "fatal"}:
            message = " ".join("".join(node.itertext()).split())
            errors.append(f"{node.get('code', 'Validation')}: {message}")
    for node in failed:
        if node.get("flag", node.get("role", "fatal")).lower() not in {
            "warning",
            "information",
            "info",
        }:
            message = " ".join("".join(node.itertext()).split())
            errors.append(f"{node.get('id', 'Validation')}: {message}")
    if not accepted or errors:
        raise ValidationError(
            errors
            or [
                "The validator rejected the invoice "
                "(schema or scenario validation failed)."
            ]
        )
    if returncode != 0:
        raise ValidatorUnavailable("The validator did not complete successfully.")
    return report.decode("utf-8")


def require_http(url):
    """Refuse anything but http(s): a configured URL must not read local files."""
    if urlsplit(url).scheme not in {"http", "https"}:
        raise ValidatorUnavailable("KOSIT_URL must be an http(s) URL.")
    return url


def daemon_version(url, *, timeout):
    """Confirm once per process that the daemon runs the pinned validator."""
    if url in _DAEMONS:
        return _DAEMONS[url]
    health = require_http(url).rstrip("/") + "/server/health"
    try:
        # require_http() rejected every scheme but http(s)
        with urllib.request.urlopen(health, timeout=timeout) as response:  # nosec B310
            body = response.read(64 * 1024)
        root = etree.fromstring(
            body, etree.XMLParser(resolve_entities=False, no_network=True)
        )
        status = root.findtext(f"{{{DAEMON_NS}}}status")
        version = root.findtext(f"{{{DAEMON_NS}}}application/{{{DAEMON_NS}}}version")
    except (OSError, ValueError, etree.XMLSyntaxError) as exc:
        raise ValidatorUnavailable(
            f"No KoSIT daemon answered at {health}: {str(exc)[:200]}"
        ) from exc
    if status != "UP" or version != VALIDATOR_VERSION:
        raise ValidatorUnavailable(
            f"KoSIT daemon reports {status}/{version}; expected UP/{VALIDATOR_VERSION}."
        )
    _DAEMONS[url] = version
    return version


def daemon_report(url, xml, *, timeout, limit):
    """POST a document to a running validator and return (status, report bytes).

    The report is the same VARL document the command line writes, so the verdict is
    still read from it by assess_report(); the status is kept as a cross-check.
    """
    # The last path segment names the input in the report.
    request = urllib.request.Request(
        require_http(url).rstrip("/") + "/" + REPORT_NAME.replace("-report", ""),
        data=xml,
        method="POST",
        headers={"Content-Type": "application/xml"},
    )
    try:
        try:
            # require_http() rejected every scheme but http(s)
            with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
                status, report = response.status, response.read(limit + 1)
        except urllib.error.HTTPError as error:
            status, report = error.code, error.read(limit + 1)
    except (OSError, ValueError) as exc:
        raise ValidatorUnavailable(
            f"KoSIT daemon did not answer: {str(exc)[:200]}"
        ) from exc
    if len(report) > limit:
        raise ProcessingFailure("Validation report exceeds the configured limit.")
    return status, report


def assess_daemon_report(status, report):
    """Verdict from the report, cross-checked against the status the daemon returned.

    assess_report() stays the single authority so a document is judged identically
    whichever transport carried it; a status that disagrees means something other
    than this validator answered, and is never resolved in the invoice's favour.
    """
    if status not in {DAEMON_ACCEPTED, DAEMON_REJECTED}:
        raise ValidatorUnavailable(
            f"KoSIT daemon could not validate the document (HTTP {status})."
        )
    try:
        text = assess_report(report, 0)
    except ValidationError:
        if status != DAEMON_REJECTED:
            raise ValidatorUnavailable(
                f"KoSIT daemon returned HTTP {status} with a rejecting report."
            ) from None
        raise
    if status != DAEMON_ACCEPTED:
        raise ValidatorUnavailable(
            f"KoSIT daemon returned HTTP {status} with an accepting report."
        )
    return text
