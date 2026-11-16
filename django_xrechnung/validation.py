"""Validation policy: what gets validated how, and what counts as an accepted result.

Two paths, deliberately separate:

``validate_generated``  bytes this package just serialized. Syntax and profile are
                        known from the invoice, so nothing is re-detected and the
                        untrusted-input pipeline is skipped.
``validate_document``   arbitrary, possibly hostile bytes. Runs the bounded,
                        isolated receipt pipeline in ``inbound_processing``.

Both end at the same pinned rules in ``kosit_runner``, which runs them on the
KoSIT validator or, without Java, on ``django_xrechnung.schematron``.
"""

import time
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.exceptions import ImproperlyConfigured, ValidationError

from .bounded import ProcessingFailure, run_bounded
from .config import config
from .kosit import (  # noqa: F401  (VALIDATOR_LABEL re-exported for services)
    RULES_VERSION,
    VALIDATOR_LABEL,
    VALIDATOR_VERSION,
    digest,
)
from .kosit_runner import (  # noqa: F401  (re-exported: documented import location)
    REPORT_NS,
    SVRL_NS,
    ValidatorUnavailable,
    assess_daemon_report,
    assess_report,
    backend_evidence,
    daemon_report,
    daemon_version,
    kosit_command,
    read_report,
    select_backend,
    validator_command,
    validator_home,
    validator_label,
)

CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
RSM = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
UBL_INVOICE = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
UBL_CREDIT_NOTE = "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
# Per invoice xml_syntax: the root elements a correct serializer can produce, mapped
# to the routing vocabulary receipt detection uses, and the profile identifier path.
GENERATED_SYNTAX = {
    "ubl": (
        {
            f"{{{UBL_INVOICE}}}Invoice": "ubl_invoice",
            f"{{{UBL_CREDIT_NOTE}}}CreditNote": "ubl_credit_note",
        },
        f"{{{CBC}}}CustomizationID",
    ),
    "cii": (
        {f"{{{RSM}}}CrossIndustryInvoice": "cii"},
        f"{{{RSM}}}ExchangedDocumentContext"
        f"/{{{RAM}}}GuidelineSpecifiedDocumentContextParameter/{{{RAM}}}ID",
    ),
}


@dataclass(frozen=True)
class ValidationOutcome:
    """What issuance needs: a verdict, the original report, and pinned evidence.

    Deliberately narrower than ``ReceiptResult``, which additionally carries the
    detection, extraction, parsing and reconciliation states a receipt needs.
    """

    validation_state: str
    report: bytes = b""
    findings: tuple = ()
    evidence: dict = field(default_factory=dict)
    profile: str = ""


def validation_limits(settings):
    """Resolve the outbound limits, or raise ImproperlyConfigured for bad settings.

    Misconfiguration is an operator error, not an invoice result: it must not be
    reported as a rejected or unavailable validation. ``django_xrechnung.checks``
    reports the same problems from ``manage.py check``.
    """
    # Imported lazily: inbound pulls in the receipt models, and validation is
    # imported by modules that load before the app registry is populated.
    from .inbound import DEFAULT_LIMITS

    supplied = settings.get("VALIDATION_LIMITS", {})
    if not isinstance(supplied, dict) or supplied.keys() - DEFAULT_LIMITS.keys():
        raise ImproperlyConfigured(
            "VALIDATION_LIMITS must use documented processing limit keys."
        )
    limits = {
        **DEFAULT_LIMITS,
        "seconds": settings.get("VALIDATOR_TIMEOUT", 60),
        **supplied,
    }
    if any(type(value) is not int or value <= 0 for value in limits.values()):
        raise ImproperlyConfigured("Validation limits must be positive integers.")
    return limits


def _declared_syntax(xml, syntax, profile):
    """Confirm the bytes declare the selected syntax and profile; return the route key.

    A cheap in-process guard against a serializer defect. It does not re-detect
    anything: the expectation comes from the invoice, and only the routing key is
    read back off the document, exactly as the receipt path routes a document.
    """
    from lxml import etree

    if syntax not in GENERATED_SYNTAX:
        raise ValidatorUnavailable(f"Cannot validate generated {syntax} output.")
    roots, profile_path = GENERATED_SYNTAX[syntax]
    try:
        root = etree.fromstring(
            xml, etree.XMLParser(resolve_entities=False, no_network=True)
        )
    except etree.XMLSyntaxError as exc:
        raise ValidatorUnavailable(
            f"Generated {syntax} is not well formed: {exc}"
        ) from exc
    if root.tag not in roots or root.findtext(profile_path) != profile:
        raise ValidatorUnavailable(
            f"Generated {syntax} does not declare the selected profile {profile}."
        )
    return roots[root.tag]


def validate_generated(xml, *, syntax, profile, settings):
    """Validate bytes this package produced; never call this on untrusted input.

    Raises ``ValidatorUnavailable`` when the validator cannot deliver a verdict, so
    an operator or tooling problem is never recorded as an invoice outcome.
    """
    from .inbound_profiles import route, scenario_repository

    started = time.monotonic()
    limits = validation_limits(settings)
    selected = route(_declared_syntax(xml, syntax, profile), profile)
    if selected is None:
        raise ValidatorUnavailable(
            f"No pinned validation route for {syntax}/{profile}."
        )
    evidence = {"limits": dict(limits)}
    try:
        with TemporaryDirectory(prefix="xrechnung-issue-") as directory:
            work = Path(directory)
            source = work / "invoice.xml"
            source.write_bytes(xml)
            home = validator_home(configured=settings.get("KOSIT_HOME", ""))
            backend = select_backend(settings, home)
            evidence.update(
                backend_evidence(backend),
                rules=RULES_VERSION,
                manifest_sha256=digest(home / "manifest.json"),
            )
            # Only KoSIT has a daemon; the Java-free backend never contacts one.
            url = settings.get("KOSIT_URL", "") if backend == "kosit" else ""
            if url:
                # The daemon was started with its own configuration, which this
                # process cannot inspect; recording ours would overstate what is
                # known. See docs/how-to/install.rst.
                evidence["transport"] = "daemon"
                evidence["scenarios"] = "daemon"
                evidence["daemon"] = daemon_version(url, timeout=limits["seconds"])
                status, report = daemon_report(
                    url,
                    xml,
                    timeout=limits["seconds"],
                    limit=limits["report_bytes"],
                )
                evidence["status"] = status
            else:
                scenarios = scenario_repository(home, selected)
                evidence.update(scenarios.evidence)
                evidence["transport"] = "cli"
                code, _, diagnostics = run_bounded(
                    validator_command(
                        backend,
                        java=settings.get("JAVA_BIN", "java"),
                        home=home,
                        scenarios=scenarios.config,
                        repository=scenarios.repository,
                        source=source,
                        output=work,
                    ),
                    seconds=limits["seconds"],
                    output_bytes=limits["output_bytes"],
                )
                evidence["returncode"] = code
                evidence["diagnostics"] = diagnostics.decode(
                    "utf-8", errors="replace"
                )[:2000]
                report = read_report(work, limits["report_bytes"])
    except (ProcessingFailure, OSError) as exc:
        raise ValidatorUnavailable(
            "Validation could not complete: " + str(exc)[:500]
        ) from exc
    finally:
        evidence["duration_seconds"] = round(time.monotonic() - started, 3)
    try:
        assess_daemon_report(status, report) if url else assess_report(report, code)
    except ValidationError as exc:
        return ValidationOutcome(
            "rejected",
            report,
            tuple(str(message)[:1000] for message in exc.messages[:20]),
            evidence,
            profile,
        )
    return ValidationOutcome("accepted", report, (), evidence, profile)


def validate_document(xml, *, settings=None):
    """Return bounded, profile-specific validation of arbitrary bytes, plus evidence."""
    from .inbound_processing import ReceiptResult, process_receipt

    settings = config.snapshot() if settings is None else settings
    limits = validation_limits(settings)
    if len(xml) > limits["input_bytes"]:
        return ReceiptResult(
            validation_state="rejected",
            findings=["XML exceeds the configured validation byte limit."],
        )
    return process_receipt(xml, settings, limits)


def require_accepted(result):
    """Report text for an accepted result; the matching exception otherwise."""
    if result.validation_state == "unavailable":
        raise ValidatorUnavailable("; ".join(result.findings))
    if result.validation_state != "accepted" or not result.report:
        raise ValidationError(
            list(result.findings) or ["Invoice validation did not accept the document."]
        )
    return bytes(result.report).decode("utf-8")


def validate_xml(xml):
    """Compatibility API: accepted report text, otherwise the existing exceptions."""
    return require_accepted(validate_document(xml))
