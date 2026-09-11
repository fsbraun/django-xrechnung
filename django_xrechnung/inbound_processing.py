"""Bounded, isolated processing for admitted receipt bytes."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from django.core.exceptions import ValidationError

from .inbound_profiles import facturx_scenario, route
from .kosit import JAR_NAME, RULES_VERSION, VALIDATOR_VERSION, digest
from .validation import ValidatorUnavailable, assess_report, validator_home


class ProcessingFailure(Exception):
    pass


def _exited(pid):
    """Report child exit without reaping it, so its pid cannot be reused yet."""
    try:
        options = os.WEXITED | os.WNOHANG | os.WNOWAIT
        return os.waitid(os.P_PID, pid, options) is not None
    except ChildProcessError:
        return True


def run_bounded(command, *, seconds, output_bytes):
    """Drain both pipes with bounded buffers and terminate the whole process group."""
    buffers = [bytearray(), bytearray()]
    exceeded = threading.Event()
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as exc:
        raise ProcessingFailure("Processor executable is unavailable.") from exc

    def drain(stream, buffer):
        try:
            while chunk := stream.read(4096):
                remaining = output_bytes - len(buffer)
                buffer.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    exceeded.set()
        finally:
            stream.close()

    threads = [
        threading.Thread(target=drain, args=(stream, buffer), daemon=True)
        for stream, buffer in zip(
            (process.stdout, process.stderr), buffers, strict=True
        )
    ]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + seconds
    reason = None
    try:
        # _exited() instead of poll(): reaping here would free the pid that killpg
        # below targets, so a recycled pid could receive the kill instead.
        while not _exited(process.pid) or any(thread.is_alive() for thread in threads):
            if exceeded.is_set():
                reason = "Processor output exceeds the configured limit."
                break
            if time.monotonic() >= deadline:
                reason = "Processing exceeded the configured time limit."
                break
            time.sleep(0.01)
    finally:
        # Also terminate descendants that retained pipes after the direct child exited.
        # The child is still unreaped here, so its group id is still its own.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        for thread in threads:
            thread.join(timeout=1)
    if reason or exceeded.is_set():
        raise ProcessingFailure(
            reason or "Processor output exceeds the configured limit."
        )
    return process.returncode, bytes(buffers[0]), bytes(buffers[1])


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
                        sys.executable,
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
            result.evidence.update(
                validator=VALIDATOR_VERSION,
                rules=RULES_VERSION,
                manifest_sha256=digest(home / "manifest.json"),
            )
            scenarios = home / "scenarios.xml"
            if selected != "xrechnung":
                scenarios = work / "scenarios.xml"
                result.evidence.update(
                    facturx_scenario(home, scenarios, result.profile)
                )
            command = [
                str(settings.get("JAVA_BIN", "java")),
                "-Xmx512m",
                "-jar",
                str(home / JAR_NAME),
                "-s",
                str(scenarios),
                "-r",
                str(home if selected == "xrechnung" else work),
                "-o",
                str(work),
                str(source),
            ]
            code, _, diagnostics = execute({"mode": "validator", "command": command})
            result.evidence["returncode"] = code
            result.evidence["diagnostics"] = diagnostics.decode(
                "utf-8", errors="replace"
            )[:2000]
            report = work / "invoice-report.xml"
            if not report.is_file():
                raise ProcessingFailure(
                    "Validator produced no report (or exceeded its file-size limit)."
                )
            with report.open("rb") as stream:
                result.report = stream.read(limits["report_bytes"] + 1)
            if len(result.report) > limits["report_bytes"]:
                result.report = b""
                raise ProcessingFailure(
                    "Validation report exceeds the configured limit."
                )
            try:
                assess_report(result.report, code)
            except ValidationError as exc:
                result.validation_state = "rejected"
                result.findings.extend(
                    str(message)[:1000] for message in exc.messages[:20]
                )
            else:
                result.validation_state = "accepted"
    except (ProcessingFailure, ValidatorUnavailable, OSError, ValueError) as exc:
        result.processing_state = "failed"
        result.validation_state = "unavailable"
        result.findings.append(str(exc)[:1000])
    finally:
        result.evidence["duration_seconds"] = round(time.monotonic() - started, 3)
    return result
