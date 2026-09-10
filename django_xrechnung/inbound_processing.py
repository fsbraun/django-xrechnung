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

from .kosit import JAR_NAME, RULES_VERSION, VALIDATOR_VERSION, digest
from .validation import ValidatorUnavailable, assess_report, validator_home

XRECHNUNG_PROFILE = (
    "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
)


class ProcessingFailure(Exception):
    pass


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
        while process.poll() is None or any(thread.is_alive() for thread in threads):
            if exceeded.is_set():
                reason = "Processor output exceeds the configured limit."
                break
            if time.monotonic() >= deadline:
                reason = "Processing exceeded the configured time limit."
                break
            time.sleep(0.01)
    finally:
        # Also terminate descendants that retained pipes after the direct child exited.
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
    evidence: dict = field(default_factory=dict)


def process_receipt(original, settings, limits):
    result = ReceiptResult(evidence={"limits": dict(limits)})
    started = time.monotonic()
    if os.name != "posix":
        result.processing_state = "failed"
        result.validation_state = "unavailable"
        result.findings = ["Isolated receipt processing requires a POSIX host."]
        return result
    if original.lstrip().startswith(b"%PDF-"):
        result.syntax = "pdf"
        result.detected_media_type = "application/pdf"
        result.findings = [
            "PDF extraction is not yet supported; original bytes retained."
        ]
        return result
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

            code, output, _ = execute({"mode": "inspect", "source": str(source)})
            if code:
                raise ProcessingFailure(
                    "XML inspection could not complete within its resource limits."
                )
            inspected = json.loads(output)
            if "error" in inspected:
                result.validation_state = "rejected"
                result.findings = [inspected["error"]]
                return result
            result.syntax = inspected["syntax"]
            result.profile = inspected["profile"]
            result.detected_media_type = inspected["detected_media_type"]
            if (
                result.syntax not in ("ubl_invoice", "ubl_credit_note")
                or result.profile != XRECHNUNG_PROFILE
            ):
                result.findings = [
                    "This syntax/profile is not supported for validation yet."
                ]
                return result
            home = validator_home(configured=settings.get("KOSIT_HOME", ""))
            result.evidence.update(
                validator=VALIDATOR_VERSION,
                rules=RULES_VERSION,
                manifest_sha256=digest(home / "manifest.json"),
            )
            command = [
                str(settings.get("JAVA_BIN", "java")),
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
                result.findings = [str(message)[:1000] for message in exc.messages[:20]]
            else:
                result.validation_state = "accepted"
    except (ProcessingFailure, ValidatorUnavailable, OSError, ValueError) as exc:
        result.processing_state = "failed"
        result.validation_state = "unavailable"
        result.findings = [str(exc)[:1000]]
    finally:
        result.evidence["duration_seconds"] = round(time.monotonic() - started, 3)
    return result
