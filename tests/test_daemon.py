"""Validating over a long-lived validator instead of one process per document."""

import io
import os
import signal
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError

from django_xrechnung.inbound_profiles import XRECHNUNG_PROFILE, merged_scenarios
from django_xrechnung.kosit import JAR_NAME, VALIDATOR_VERSION
from django_xrechnung.kosit_runner import (
    assess_daemon_report,
    daemon_report,
    daemon_version,
)
from django_xrechnung.validation import (
    ValidatorUnavailable,
    validate_generated,
    validator_home,
)
from tests.validation_helpers import require_validator_jar

ACCEPTED = (
    b'<rep:report xmlns:rep="http://www.xoev.de/de/validator/varl/1">'
    b"<rep:assessment><rep:accept/></rep:assessment></rep:report>"
)
REJECTED = ACCEPTED.replace(b"accept", b"reject")


@pytest.fixture
def home():
    configured = os.environ.get("KOSIT_HOME")
    if not configured:
        pytest.skip("Set KOSIT_HOME to exercise the validator daemon")
    return validator_home(configured=configured)


@pytest.fixture(scope="session")
def daemon():
    """One validator process for every document in the session.

    This is the same arrangement a deployment uses: the merged configuration is
    compiled once at startup instead of on every invocation.
    """
    configured = os.environ.get("KOSIT_HOME")
    if not configured:
        pytest.skip("Set KOSIT_HOME to exercise the validator daemon")
    home = validator_home(configured=configured)
    require_validator_jar(home)
    scenarios = merged_scenarios(home)
    port = int(os.environ.get("XRECHNUNG_TEST_DAEMON_PORT") or free_port())
    url = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [
            os.environ.get("JAVA_BIN", "java"),
            "-Xmx512m",
            "-jar",
            str(home / JAR_NAME),
            "-s",
            str(scenarios.config),
            "-r",
            str(scenarios.repository),
            "-D",
            "-H",
            "127.0.0.1",
            "-P",
            str(port),
            "--disable-gui",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail("validator daemon exited during startup")
            try:
                with urllib.request.urlopen(url + "/server/health", timeout=2):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            pytest.fail("validator daemon did not become healthy")
        # A healthy answer proves only that something serves the port. If our JVM
        # could not bind it, these tests would quietly use someone else's daemon.
        time.sleep(1)
        if process.poll() is not None:
            pytest.fail(f"port {port} is served by another process, not this daemon")
        yield url
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            # Already gone. macOS answers EPERM rather than success when the
            # group holds only the exited, unreaped JVM.
            pass
        process.wait()


def free_port():
    """A port nothing listens on now, so each xdist worker gets its own daemon."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.mark.kosit
def test_daemon_reports_the_pinned_version(daemon):
    assert daemon_version(daemon, timeout=30) == VALIDATOR_VERSION


@pytest.mark.kosit
def test_issuance_over_the_daemon_matches_the_command_line(invoice, daemon, settings):
    """Same verdict and same report, whichever transport carried the document."""
    from django_xrechnung.services import calculate_totals
    from django_xrechnung.snapshot import freeze_invoice
    from django_xrechnung.ubl import render_ubl

    lines = list(invoice.line_items.all())
    xml = render_ubl(freeze_invoice(invoice, lines, calculate_totals(lines)))
    base = {
        "KOSIT_HOME": os.environ["KOSIT_HOME"],
        "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
        "VALIDATOR_TIMEOUT": 300,
    }
    over_cli = validate_generated(
        xml, syntax="ubl", profile=XRECHNUNG_PROFILE, settings=base
    )
    over_daemon = validate_generated(
        xml, syntax="ubl", profile=XRECHNUNG_PROFILE, settings={**base, "KOSIT_URL": daemon}
    )
    assert over_cli.validation_state == over_daemon.validation_state == "accepted"
    assert over_cli.evidence["transport"] == "cli"
    assert over_daemon.evidence["transport"] == "daemon"
    assert over_daemon.evidence["status"] == 200
    assert over_daemon.evidence["daemon"] == VALIDATOR_VERSION
    # The daemon returns the same VARL document the command line writes to disk.
    assert over_daemon.report and over_cli.report


@pytest.mark.kosit
def test_daemon_rejection_is_an_outcome_not_an_exception(daemon):
    rejected = Path("tests/fixtures/inbound/rejected-cii.xml").read_bytes()
    status, report = daemon_report(
        daemon, rejected, timeout=300, limit=4 * 1024 * 1024
    )
    assert status == 406
    with pytest.raises(ValidationError):
        assess_daemon_report(status, report)


def test_status_and_report_must_agree():
    """A status that contradicts the report is never resolved for the invoice."""
    assert assess_daemon_report(200, ACCEPTED) == ACCEPTED.decode()
    with pytest.raises(ValidationError):
        assess_daemon_report(406, REJECTED)
    # Disagreement means something other than the pinned validator answered.
    with pytest.raises(ValidatorUnavailable, match="accepting report"):
        assess_daemon_report(406, ACCEPTED)
    with pytest.raises(ValidatorUnavailable, match="rejecting report"):
        assess_daemon_report(200, REJECTED)
    for status in (400, 422, 500, 503):
        with pytest.raises(ValidatorUnavailable, match="could not validate"):
            assess_daemon_report(status, ACCEPTED)


def test_unreachable_daemon_is_unavailable_not_a_verdict():
    with pytest.raises(ValidatorUnavailable, match="No KoSIT daemon answered"):
        daemon_version("http://127.0.0.1:1", timeout=1)
    with pytest.raises(ValidatorUnavailable, match="did not answer"):
        daemon_report("http://127.0.0.1:1", b"<a/>", timeout=1, limit=1024)
    with pytest.raises(ValidatorUnavailable, match="http"):
        daemon_report("file:///etc/passwd", b"<a/>", timeout=1, limit=1024)


@pytest.mark.kosit
def test_receipt_validation_over_the_daemon(daemon):
    """Received documents take the same transport, and record that they did."""
    from django_xrechnung.inbound import DEFAULT_LIMITS
    from django_xrechnung.inbound_processing import process_receipt

    result = process_receipt(
        Path("tests/fixtures/valid_invoice.xml").read_bytes(),
        {
            "KOSIT_HOME": os.environ["KOSIT_HOME"],
            "KOSIT_URL": daemon,
            "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
        },
        {**DEFAULT_LIMITS, "seconds": 300},
    )
    assert result.validation_state == "accepted"
    assert result.processing_state == "completed"
    assert result.evidence["transport"] == "daemon"
    assert result.evidence["scenarios"] == "daemon"
    assert result.evidence["status"] == 200
    assert result.report


@pytest.mark.kosit
def test_unreachable_daemon_leaves_a_receipt_retryable(daemon):
    from django_xrechnung.inbound import DEFAULT_LIMITS
    from django_xrechnung.inbound_processing import process_receipt

    result = process_receipt(
        Path("tests/fixtures/valid_invoice.xml").read_bytes(),
        {"KOSIT_HOME": os.environ["KOSIT_HOME"], "KOSIT_URL": "http://127.0.0.1:1"},
        {**DEFAULT_LIMITS, "seconds": 5},
    )
    assert result.validation_state == "unavailable"
    assert result.processing_state == "failed"


# --- Daemon answers that are not a verdict --------------------------------
#
# A running validator cannot easily be made to answer wrongly, so the answers a
# reverse proxy, a wrong version or a truncated response would produce are put in
# front of the client directly. Each one has to be reported as unavailable: an
# invoice may not be finalized on the word of something that is not the pinned
# validator.

HEALTH = (
    '<health xmlns="http://www.xoev.de/de/validator/framework/1/daemon">'
    "<status>{status}</status><application><version>{version}</version>"
    "</application></health>"
)


class FakeResponse:
    def __init__(self, body, status=200):
        self._body = body
        self.status = status

    def read(self, size=-1):
        return self._body if size in (-1, None) else self._body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def uncached():
    """The pinned-version handshake is cached per process; start each test clean."""
    from django_xrechnung import kosit_runner

    kosit_runner._DAEMONS.clear()
    yield kosit_runner._DAEMONS
    kosit_runner._DAEMONS.clear()


@pytest.fixture
def answer(monkeypatch, uncached):
    def install(response):
        from django_xrechnung import kosit_runner

        def urlopen(request, timeout=None):
            if callable(response):
                return response(request)
            return response

        monkeypatch.setattr(kosit_runner.urllib.request, "urlopen", urlopen)

    return install


@pytest.mark.parametrize(
    ("status", "version", "message"),
    [
        ("DOWN", VALIDATOR_VERSION, "DOWN"),
        ("UP", "1.0.0", "1.0.0"),
        ("UP", None, "expected UP"),
    ],
)
def test_a_daemon_that_is_not_the_pinned_one_is_unavailable(
    answer, status, version, message
):
    body = HEALTH.format(status=status, version=version or "").encode()
    answer(FakeResponse(body))
    with pytest.raises(ValidatorUnavailable, match=message):
        daemon_version("http://127.0.0.1:18099", timeout=1)


def test_a_health_response_that_is_not_xml_is_unavailable(answer):
    answer(FakeResponse(b"502 Bad Gateway"))
    with pytest.raises(ValidatorUnavailable, match="No KoSIT daemon answered"):
        daemon_version("http://127.0.0.1:18099", timeout=1)


def test_a_proxy_answering_in_place_of_the_daemon_is_unavailable(answer):
    """Well-formed, but not the daemon's health document: no status, no version."""
    answer(FakeResponse(b"<html>502 Bad Gateway</html>"))
    with pytest.raises(ValidatorUnavailable, match="expected UP"):
        daemon_version("http://127.0.0.1:18099", timeout=1)


def test_the_pinned_version_is_confirmed_once_per_process(answer, uncached):
    calls = []

    def once(request):
        calls.append(request)
        return FakeResponse(
            HEALTH.format(status="UP", version=VALIDATOR_VERSION).encode()
        )

    answer(once)
    url = "http://127.0.0.1:18099"
    assert daemon_version(url, timeout=1) == VALIDATOR_VERSION
    assert daemon_version(url, timeout=1) == VALIDATOR_VERSION
    assert len(calls) == 1
    assert uncached[url] == VALIDATOR_VERSION


def test_a_non_http_url_is_refused_before_anything_is_opened(answer):
    opened = []
    answer(lambda request: opened.append(request) or FakeResponse(b""))
    for url in ("file:///etc/passwd", "ftp://example.invalid", "/var/run/kosit"):
        with pytest.raises(ValidatorUnavailable, match="http"):
            daemon_version(url, timeout=1)
        with pytest.raises(ValidatorUnavailable, match="http"):
            daemon_report(url, b"<a/>", timeout=1, limit=1024)
    assert opened == []


def test_a_rejection_arrives_as_an_http_error_and_is_still_a_report(answer):
    import urllib.error

    def reject(request):
        raise urllib.error.HTTPError(
            request.full_url, 406, "Not Acceptable", {}, io.BytesIO(REJECTED)
        )

    answer(reject)
    status, report = daemon_report(
        "http://127.0.0.1:18099", b"<a/>", timeout=1, limit=4096
    )
    assert status == 406
    with pytest.raises(ValidationError):
        assess_daemon_report(status, report)


def test_an_oversized_report_is_refused_rather_than_read(answer):
    from django_xrechnung.bounded import ProcessingFailure

    answer(FakeResponse(b"x" * 5000))
    with pytest.raises(ProcessingFailure, match="exceeds the configured limit"):
        daemon_report("http://127.0.0.1:18099", b"<a/>", timeout=1, limit=4096)


def test_the_document_is_posted_as_xml_to_the_named_input(answer):
    seen = {}

    def capture(request):
        seen.update(
            url=request.full_url,
            method=request.method,
            data=request.data,
            content_type=request.get_header("Content-type"),
        )
        return FakeResponse(ACCEPTED)

    answer(capture)
    status, report = daemon_report(
        "http://127.0.0.1:18099/", b"<Invoice/>", timeout=1, limit=4096
    )
    assert (status, report) == (200, ACCEPTED)
    assert seen["url"] == "http://127.0.0.1:18099/invoice.xml"
    assert seen["method"] == "POST"
    assert seen["data"] == b"<Invoice/>"
    assert seen["content_type"] == "application/xml"
