"""The scenario repository command: what it writes, and when it refuses.

The command exists so one long-lived validator can be started from a directory
that outlives the process. It is the documented way to set the daemon up, so its
refusals have to be legible rather than a traceback.
"""

from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from django_xrechnung.kosit_runner import ValidatorUnavailable
from django_xrechnung.management.commands import xrechnung_scenarios
from tests.validation_helpers import fake_kosit_home


def scenarios(*args):
    out = StringIO()
    call_command("xrechnung_scenarios", *args, stdout=out, stderr=StringIO())
    return out.getvalue()


@pytest.fixture
def home(settings, tmp_path):
    installation = fake_kosit_home(tmp_path / "kosit")
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(installation)}
    return installation


def test_prepares_a_durable_repository(home, tmp_path):
    destination = tmp_path / "scenarios"
    report = scenarios(str(destination))

    assert "xrechnung" in report
    assert (destination / "scenarios-xrechnung.xml").is_file()
    # Everything needed to start the validator is printed, including where the jar
    # is and which configuration to serve.
    assert str(destination) in report
    assert "-D -H 127.0.0.1 -P 8081 --disable-gui" in report
    assert "KOSIT_URL" in report and "http://127.0.0.1:8081" in report
    assert "loopback" in report


def test_port_reaches_both_the_command_and_the_setting(home, tmp_path):
    report = scenarios(str(tmp_path / "scenarios"), "--port", "9099")
    assert "-P 9099" in report
    assert "http://127.0.0.1:9099" in report


def test_existing_directory_is_refused_without_replace(home, tmp_path):
    destination = tmp_path / "scenarios"
    destination.mkdir()
    keep = destination / "keep.txt"
    keep.write_text("existing", encoding="utf-8")
    with pytest.raises(CommandError, match="Pass --replace"):
        scenarios(str(destination))
    assert keep.read_text(encoding="utf-8") == "existing"


def test_replace_rebuilds_the_directory(home, tmp_path):
    destination = tmp_path / "scenarios"
    destination.mkdir()
    (destination / "stale.txt").write_text("old", encoding="utf-8")
    scenarios(str(destination), "--replace")
    assert not (destination / "stale.txt").exists()
    assert (destination / "scenarios-xrechnung.xml").is_file()


def test_unusable_installation_is_reported_not_raised(settings, tmp_path):
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(tmp_path / "absent")}
    with pytest.raises(CommandError, match="missing or changed"):
        scenarios(str(tmp_path / "scenarios"))
    assert not (tmp_path / "scenarios").exists()


def test_unconfigured_installation_is_reported_not_raised(settings, tmp_path):
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": ""}
    with pytest.raises(CommandError, match="Configure KOSIT_HOME"):
        scenarios(str(tmp_path / "scenarios"))


def test_missing_facturx_rules_still_serve_the_xrechnung_route(
    home, tmp_path, monkeypatch
):
    # Without the [inbound] extra there is no all-routes configuration, so the
    # command must name the single route it can serve rather than a file it did
    # not write.
    monkeypatch.setattr(
        xrechnung_scenarios,
        "build_repository",
        lambda installation, destination: {
            "xrechnung": _only_xrechnung(installation, destination)
        },
    )
    destination = tmp_path / "scenarios"
    report = scenarios(str(destination))
    assert "django-xrechnung[inbound]" in report
    assert f"-s {destination / 'scenarios-xrechnung.xml'}" in report
    assert "scenarios-all.xml" not in report


def _only_xrechnung(installation, destination):
    from django_xrechnung.inbound_profiles import build_repository

    return build_repository(installation, destination, rules=None)["xrechnung"]


def test_facturx_rules_serve_the_merged_configuration(home, tmp_path, monkeypatch):
    monkeypatch.setattr(
        xrechnung_scenarios,
        "build_repository",
        lambda installation, destination: {
            "xrechnung": "a",
            "basic": "b",
            "all": "c",
        },
    )
    destination = tmp_path / "scenarios"
    report = scenarios(str(destination))
    assert f"-s {destination / 'scenarios-all.xml'}" in report
    assert "django-xrechnung[inbound]" not in report
    assert "Prepared 3 route(s)" in report


def test_java_binary_from_the_settings_is_the_one_printed(settings, home, tmp_path):
    settings.DJANGO_XRECHNUNG = {
        "KOSIT_HOME": str(home),
        "JAVA_BIN": "/opt/jdk21/bin/java",
    }
    report = scenarios(str(tmp_path / "scenarios"))
    assert "/opt/jdk21/bin/java -Xmx512m -jar" in report
    assert str(Path(home) / "validator-1.6.3-standalone.jar") in report


def test_validator_unavailable_is_never_a_traceback(home, tmp_path, monkeypatch):
    def unavailable(*args, **kwargs):
        raise ValidatorUnavailable("scenarios.xml could not be read")

    monkeypatch.setattr(xrechnung_scenarios, "validator_home", unavailable)
    with pytest.raises(CommandError, match="could not be read"):
        scenarios(str(tmp_path / "scenarios"))
