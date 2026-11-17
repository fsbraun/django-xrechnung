"""Bounded, isolated processing for admitted receipt bytes.

Untrusted input only: every step is size-, depth- and time-bounded and runs in a
separate resource-limited process. Bytes this package generated itself take the
shorter ``validation.validate_generated`` path instead.
"""

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from django.core.exceptions import ValidationError

# run_bounded is re-exported: existing callers and tests patch it here.
from .bounded import ProcessingFailure, python_executable, run_bounded  # noqa: F401
from .inbound_profiles import route, scenario_repository
from .kosit import RULES_VERSION, digest
from .kosit_runner import (
    ValidatorUnavailable,
    assess_daemon_report,
    assess_report,
    backend_evidence,
    daemon_report,
    daemon_version,
    read_report,
    select_backend,
    validator_command,
    validator_home,
)

# Writable memory for the Java-free validator on an untrusted document, in place
# of the -Xmx its JVM counterpart is started with. See inbound_worker.main().
VALIDATOR_MEMORY_BYTES = 1024 * 1024 * 1024


@dataclass
class ReceiptResult:
    processing_state: str = "completed"
    validation_state: str = "unsupported"
    parsing_state: str = "not_run"
    reconciliation_state: str = "not_run"
    syntax: str = ""
    profile: str = ""
    detected_media_type: str = ""
    findings: list = field(default_factory=list)
    report: bytes = b""
    extracted_xml: bytes = b""
    evidence: dict = field(default_factory=dict)
    parsed: dict = field(default_factory=dict)
    reconciliation: dict = field(default_factory=dict)


def process_receipt(original, settings, limits):
    result = ReceiptResult(evidence={"limits": dict(limits)})
    started = time.monotonic()
    if os.name != "posix":
        result.processing_state = "failed"
        result.validation_state = "unavailable"
        result.findings = ["Isolated receipt processing requires a POSIX host."]
        return result
    is_pdf = original.lstrip().startswith(b"%PDF-")
    if is_pdf:
        result.syntax = "pdf"
        result.detected_media_type = "application/pdf"
    try:
        with tempfile.TemporaryDirectory(prefix="xrechnung-receipt-") as directory:
            work = Path(directory)
            source = work / "invoice.xml"
            source.write_bytes(original)
            task_file = work / "task.json"

            def execute(task):
                remaining = limits["seconds"] - (time.monotonic() - started)
                if remaining <= 0:
                    raise ProcessingFailure(
                        "Processing exceeded the configured time limit."
                    )
                task_file.write_text(json.dumps({**task, "limits": limits}))
                return run_bounded(
                    [
                        python_executable(),
                        "-m",
                        "django_xrechnung.inbound_worker",
                        str(task_file),
                    ],
                    seconds=remaining,
                    output_bytes=limits["output_bytes"],
                )

            code, output, _ = execute(
                {"mode": "pdf" if is_pdf else "inspect", "source": str(source)}
            )
            if code:
                raise ProcessingFailure(
                    "XML inspection could not complete within its resource limits."
                )
            inspected = json.loads(output)
            if is_pdf:
                result.evidence["container"] = "pdf"
                result.evidence.update(
                    {
                        k: inspected[k]
                        for k in ("attachments", "extractor", "selected_attachment")
                        if k in inspected
                    }
                )
                extracted = work / "extracted.xml"
                if extracted.is_file():
                    with extracted.open("rb") as stream:
                        result.extracted_xml = stream.read(limits["expanded_bytes"] + 1)
                    if len(result.extracted_xml) > limits["expanded_bytes"]:
                        result.extracted_xml = b""
                        raise ProcessingFailure(
                            "Extracted XML exceeds the configured limit."
                        )
                    source.write_bytes(result.extracted_xml)
            if "unavailable" in inspected:
                raise ProcessingFailure(inspected["unavailable"])
            if "unsupported" in inspected:
                result.findings = [inspected["unsupported"]]
                return result
            if "error" in inspected:
                result.validation_state = "rejected"
                result.findings = [inspected["error"]]
                return result
            result.syntax = inspected["syntax"]
            result.profile = inspected["profile"]
            result.detected_media_type = (
                "application/pdf" if is_pdf else inspected["detected_media_type"]
            )
            parsed_file = work / "parsed.json"
            if parsed_file.is_file():
                with parsed_file.open("rb") as stream:
                    snapshot = stream.read(
                        max(limits["report_bytes"], limits["expanded_bytes"]) + 1
                    )
                if len(snapshot) > max(
                    limits["report_bytes"], limits["expanded_bytes"]
                ):
                    raise ProcessingFailure(
                        "Parsed snapshot exceeds the configured file limit."
                    )
                parsed = json.loads(snapshot)
                for name in (
                    "parsed",
                    "reconciliation",
                    "parsing_state",
                    "reconciliation_state",
                ):
                    setattr(result, name, parsed[name])
                result.findings.extend(parsed["findings"])
            selected = route(result.syntax, result.profile)
            if selected is None:
                result.findings.append(
                    "This syntax/profile is not supported for validation yet."
                )
                return result
            home = validator_home(configured=settings.get("KOSIT_HOME", ""))
            backend = select_backend(settings, home)
            result.evidence.update(
                backend_evidence(backend),
                rules=RULES_VERSION,
                manifest_sha256=digest(home / "manifest.json"),
            )
            # Only KoSIT has a daemon; see validate_generated().
            url = settings.get("KOSIT_URL", "") if backend == "kosit" else ""
            if url:
                # The daemon holds its own configuration; see validate_generated().
                result.evidence["transport"] = "daemon"
                result.evidence["scenarios"] = "daemon"
                result.evidence["daemon"] = daemon_version(
                    url, timeout=limits["seconds"]
                )
                status, result.report = daemon_report(
                    url,
                    source.read_bytes(),
                    timeout=limits["seconds"],
                    limit=limits["report_bytes"],
                )
                result.evidence["status"] = status
            else:
                scenarios = scenario_repository(home, selected)
                result.evidence.update(scenarios.evidence)
                result.evidence["transport"] = "cli"
                command = validator_command(
                    backend,
                    java=settings.get("JAVA_BIN", "java"),
                    home=home,
                    scenarios=scenarios.config,
                    repository=scenarios.repository,
                    source=source,
                    output=work,
                )
                code, _, diagnostics = execute(
                    {
                        "mode": "validator",
                        "command": command,
                        "memory_bytes": (
                            VALIDATOR_MEMORY_BYTES if backend == "python" else 0
                        ),
                    }
                )
                result.evidence["returncode"] = code
                result.evidence["diagnostics"] = diagnostics.decode(
                    "utf-8", errors="replace"
                )[:2000]
                result.report = read_report(work, limits["report_bytes"])
            try:
                if url:
                    assess_daemon_report(status, result.report)
                else:
                    assess_report(result.report, code)
            except ValidationError as exc:
                result.validation_state = "rejected"
                # Ahead of the parsing and reconciliation notes gathered earlier:
                # these are why the document was rejected, and callers such as
                # require_accepted() surface the first findings.
                result.findings[:0] = [
                    str(message)[:1000] for message in exc.messages[:20]
                ]
            else:
                result.validation_state = "accepted"
    except (ProcessingFailure, ValidatorUnavailable, OSError, ValueError) as exc:
        result.processing_state = "failed"
        result.validation_state = "unavailable"
        result.findings.append(str(exc)[:1000])
    finally:
        result.evidence["duration_seconds"] = round(time.monotonic() - started, 3)
    return result
