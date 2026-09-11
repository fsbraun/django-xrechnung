"""Run the official local validator and fail closed on missing or rejected reports."""

import json
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured, ValidationError
from lxml import etree

from .config import config
from .kosit import JAR_NAME, VALIDATOR_LABEL, digest

REPORT_NS = "http://www.xoev.de/de/validator/varl/1"
SVRL_NS = "http://purl.oclc.org/dsdl/svrl"


class ValidatorUnavailable(Exception):
    """The validator could not complete; this is not a valid invoice result."""


def validator_home(*, configured=None):
    if configured is None:
        configured = config.get("KOSIT_HOME")
    if not configured:
        raise ValidatorUnavailable(
            "Configure KOSIT_HOME with the pinned KoSIT installation before finalizing."
        )
    home = Path(configured).resolve()
    try:
        manifest = json.loads((home / "manifest.json").read_text(encoding="utf-8"))
        if manifest["version"] != VALIDATOR_LABEL:
            raise ValueError("Wrong validator version")
        files = manifest["files"]
        if JAR_NAME not in files or "scenarios.xml" not in files:
            raise ValueError("Incomplete validator installation")
        for filename, checksum in files.items():
            path = (home / filename).resolve()
            if home not in path.parents or digest(path) != checksum:
                raise ValueError("Modified validator installation")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValidatorUnavailable(
            "KoSIT installation is missing or changed. Reinstall the pinned distribution."
        ) from exc
    return home


def assess_report(report, returncode):
    try:
        root = etree.fromstring(
            report, parser=etree.XMLParser(resolve_entities=False, no_network=True)
        )
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise ValidatorUnavailable(
            "KoSIT returned an unreadable validation report."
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
            or ["KoSIT rejected the invoice (schema or scenario validation failed)."]
        )
    if returncode != 0:
        raise ValidatorUnavailable("KoSIT did not complete successfully.")
    return report.decode("utf-8")


def validation_limits(settings):
    """Resolve the outbound limits, or raise ImproperlyConfigured for bad settings.

    Misconfiguration is an operator error, not an invoice result: it must not be
    reported as a rejected or unavailable validation. ``django_xrechnung.checks``
    reports the same problems from ``manage.py check``.
    """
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


def validate_document(xml, *, settings=None):
    """Return bounded, profile-specific validation and immutable evidence values."""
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
    if result.validation_state == "unavailable":
        raise ValidatorUnavailable("; ".join(result.findings))
    if result.validation_state != "accepted" or not result.report:
        raise ValidationError(
            result.findings or ["Invoice validation did not accept the document."]
        )
    return bytes(result.report).decode("utf-8")


def validate_xml(xml):
    """Compatibility API: accepted report text, otherwise the existing exceptions."""
    return require_accepted(validate_document(xml))
