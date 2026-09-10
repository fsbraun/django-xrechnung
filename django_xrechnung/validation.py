"""Run the official local validator and fail closed on missing or rejected reports."""

import json
import subprocess
import tempfile
from pathlib import Path

from django.core.exceptions import ValidationError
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


def validate_xml(xml):
    home = validator_home()
    with tempfile.TemporaryDirectory(prefix="xrechnung-validation-") as directory:
        work = Path(directory)
        source = work / "invoice.xml"
        source.write_bytes(xml)
        command = [
            str(config.get("JAVA_BIN")),
            "-Xmx512m",
            "-jar",
            str(home / JAR_NAME),
            "-s",
            str(home / "scenarios.xml"),
            "-r",
            str(home),
            "-o",
            str(work),
            str(source),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                timeout=int(config.get("VALIDATOR_TIMEOUT")),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValidatorUnavailable(
                "KoSIT could not run or timed out. Check Java and the validator installation."
            ) from exc
        report = work / "invoice-report.xml"
        if not report.is_file():
            raise ValidatorUnavailable(
                "KoSIT produced no validation report. Check the validator installation."
            )
        return assess_report(report.read_bytes(), result.returncode)
