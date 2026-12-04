"""The setup report: what it says, and when it refuses."""

import shutil
import subprocess
import sys
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from tests.validation_helpers import fake_kosit_home


@pytest.fixture
def java(monkeypatch):
    """A Java that is present and reports a version, so tests do not need one."""
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/java")

    def run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, b"", b'openjdk version "21"\n')

    monkeypatch.setattr(subprocess, "run", run)


def doctor(*args):
    out = StringIO()
    call_command("xrechnung_doctor", *args, stdout=out, stderr=StringIO())
    return out.getvalue()


def failing_doctor(*args):
    out = StringIO()
    with pytest.raises(CommandError) as raised:
        call_command("xrechnung_doctor", *args, stdout=out, stderr=StringIO())
    return out.getvalue(), str(raised.value)


def test_reports_everything_in_place(settings, tmp_path, java):
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(fake_kosit_home(tmp_path / "k"))}
    report = doctor("--skip-pdf")
    assert "Everything needed is in place" in report
    assert "KoSIT 1.6.3" in report and "Scenario repository" in report
    # Optional tooling that is absent is reported, but is not a failure.
    assert "not configured (a process per document)" in report
    assert "issued on the structural checks alone" in report


def test_refuses_without_a_validator(settings, java):
    settings.DJANGO_XRECHNUNG = {}
    report, error = failing_doctor("--skip-pdf")
    assert "KOSIT_HOME is not configured" in report
    assert "python -m django_xrechnung.kosit" in report
    assert "cannot be issued" in error


def test_reports_a_changed_validator_installation(settings, tmp_path, java):
    home = fake_kosit_home(tmp_path / "k")
    (home / "scenarios.xml").write_text("tampered")
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(home)}
    report, _ = failing_doctor("--skip-pdf")
    assert "missing or changed" in report
    assert "Reinstall" in report


def test_reports_a_missing_java(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    settings.DJANGO_XRECHNUNG = {
        "KOSIT_HOME": str(fake_kosit_home(tmp_path / "k")),
        "JAVA_BIN": "java-that-is-not-installed",
    }
    report, _ = failing_doctor("--skip-pdf")
    assert "not found: java-that-is-not-installed" in report
    assert "JAVA_BIN" in report


def test_reports_a_java_that_will_not_run(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/java")

    def boom(command, **kwargs):
        raise OSError("exec format error")

    monkeypatch.setattr(subprocess, "run", boom)
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(fake_kosit_home(tmp_path / "k"))}
    report, _ = failing_doctor("--skip-pdf")
    assert "did not run" in report


def test_reports_a_pdf_stack_without_pango(settings, tmp_path, java, monkeypatch):
    # Setting the module to None makes `import weasyprint` raise, as a missing
    # Pango does.
    monkeypatch.setitem(sys.modules, "weasyprint", None)
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(fake_kosit_home(tmp_path / "k"))}
    report, _ = failing_doctor()
    assert "libpango" in report


def test_skip_pdf_does_not_import_weasyprint(settings, tmp_path, java, monkeypatch):
    monkeypatch.delitem(sys.modules, "weasyprint", raising=False)
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(fake_kosit_home(tmp_path / "k"))}
    assert "PDF rendering                skipped" in doctor("--skip-pdf")
    assert "weasyprint" not in sys.modules


def test_reports_a_broken_verapdf_jar(settings, tmp_path, java):
    settings.DJANGO_XRECHNUNG = {
        "KOSIT_HOME": str(fake_kosit_home(tmp_path / "k")),
        "VERAPDF_JAR": str(tmp_path / "missing.jar"),
    }
    report, _ = failing_doctor("--skip-pdf")
    # Reported twice on purpose: the configuration check and the tooling probe.
    assert "VERAPDF_JAR is not a file" in report
    assert "python -m django_xrechnung.verapdf" in report


def test_reports_an_unreachable_daemon(settings, tmp_path, java):
    settings.DJANGO_XRECHNUNG = {
        "KOSIT_HOME": str(fake_kosit_home(tmp_path / "k")),
        "KOSIT_URL": "http://127.0.0.1:1",
    }
    report, _ = failing_doctor("--skip-pdf")
    assert "No KoSIT daemon answered" in report


def test_reports_a_missing_optional_extra(settings, tmp_path, java, monkeypatch):
    from importlib.metadata import PackageNotFoundError

    import django_xrechnung.management.commands.xrechnung_doctor as command

    def missing(name):
        if name == "pypdf":
            raise PackageNotFoundError(name)
        return "1.0"

    monkeypatch.setattr(command, "version", missing)
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(fake_kosit_home(tmp_path / "k"))}
    report = doctor("--skip-pdf")
    assert "missing pypdf" in report
    assert "django-xrechnung[inbound]" in report


def test_reports_a_legacy_setting(settings, tmp_path, java):
    settings.DJANGO_XRECHNUNG = {"CURRENCY": "EUR"}
    report, _ = failing_doctor("--skip-pdf")
    assert "Unsupported legacy XRechnung settings" in report
