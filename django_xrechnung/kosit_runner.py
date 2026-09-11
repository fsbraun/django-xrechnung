"""Invoke the pinned KoSIT validator and read its verdict.

Layered below both callers: issuance (``validation.validate_generated``) and receipt
processing (``inbound_processing.process_receipt``) depend on this module, and it
depends on neither. Configuration is passed in, never read from Django settings.
"""

import json
from pathlib import Path

from django.core.exceptions import ValidationError
from lxml import etree

from .bounded import ProcessingFailure
from .kosit import JAR_NAME, VALIDATOR_LABEL, digest

REPORT_NS = "http://www.xoev.de/de/validator/varl/1"
SVRL_NS = "http://purl.oclc.org/dsdl/svrl"
REPORT_NAME = "invoice-report.xml"


class ValidatorUnavailable(Exception):
    """The validator could not complete; this is not a valid invoice result."""


def validator_home(*, configured=None):
    if configured is None:
        from .config import config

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


def kosit_command(*, java, home, scenarios, repository, source, output):
    """The command line both callers run, however they choose to bound it."""
    return [
        str(java),
        "-Xmx512m",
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
