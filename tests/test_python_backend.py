"""The Java-free backend: when it is selected, and that it judges as KoSIT does."""

import json
import os
import shutil
import zipfile
from io import StringIO
from pathlib import Path

import pytest
from django.core.checks import Error
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from lxml import etree

from django_xrechnung import kosit, kosit_runner
from django_xrechnung.bounded import ProcessingFailure, run_bounded
from django_xrechnung.checks import check_environment
from django_xrechnung.inbound_profiles import XRECHNUNG_PROFILE, scenario_repository
from django_xrechnung.kosit_runner import (
    REPORT_NS,
    ValidatorUnavailable,
    assess_report,
    read_report,
    schematron_command,
    select_backend,
    validator_home,
    validator_label,
)
from django_xrechnung.validation import (
    validate_document,
    validate_generated,
    validation_limits,
)
from tests.validation_helpers import fake_kosit_home

CORPUS = Path(__file__).parent / "fixtures" / "inbound"
# Every XML case that reaches the validator; the rest are refused before it.
VALIDATED = [
    case
    for case in json.loads((CORPUS / "manifest.json").read_text())["cases"]
    if case["file"].endswith(".xml")
    and case["expected_state"] in {"accepted", "rejected"}
    and case["profile"]
]
ACCEPTED = (
    b'<rep:report xmlns:rep="http://www.xoev.de/de/validator/varl/1">'
    b"<rep:assessment><rep:accept/></rep:assessment></rep:report>"
)


def rules_only_home(directory):
    """A synthetic installation as ``kosit --rules-only`` leaves it: no jar."""
    home = fake_kosit_home(directory)
    (home / kosit.JAR_NAME).unlink()
    manifest = json.loads((home / "manifest.json").read_text())
    del manifest["files"][kosit.JAR_NAME]
    (home / "manifest.json").write_text(json.dumps(manifest))
    return home


@pytest.fixture
def with_saxon(monkeypatch):
    monkeypatch.setattr(kosit_runner, "saxon_version", lambda: "13.1.1")


@pytest.fixture
def without_saxon(monkeypatch):
    monkeypatch.setattr(kosit_runner, "saxon_version", lambda: None)


# --- installation ---------------------------------------------------------------


def test_rules_only_install_leaves_out_the_validator(tmp_path, monkeypatch):
    rules = tmp_path / "rules.zip"
    with zipfile.ZipFile(rules, "w") as bundle:
        bundle.writestr("scenarios.xml", b"<scenarios/>")
        bundle.writestr("resources/rule.xsl", b"<xsl/>")
    monkeypatch.setattr(kosit, "RULES_SHA256", kosit.digest(rules))
    peppol = tmp_path / "peppol.zip"
    with zipfile.ZipFile(peppol, "w") as bundle:
        bundle.writestr("scenarios.xml", b"<scenarios/>")
    monkeypatch.setattr(kosit, "PEPPOL_SHA256", kosit.digest(peppol))
    # No validator archive is offered, and nothing may be downloaded in its place.
    monkeypatch.setattr(
        kosit.urllib.request,
        "urlopen",
        lambda *a, **kw: pytest.fail("rules-only must not download the validator"),
    )
    home = kosit.install(
        tmp_path / "rules", rules_archive=rules, rules_only=True, peppol_archive=peppol
    )
    manifest = json.loads((home / "manifest.json").read_text())
    # The Peppol rules run without Java too, so a rules-only home keeps them.
    assert set(manifest["files"]) == {
        "scenarios.xml",
        "resources/rule.xsl",
        "peppol/scenarios.xml",
    }
    assert not (home / kosit.JAR_NAME).exists()
    # The same verification as a full installation accepts it.
    assert validator_home(configured=str(home)) == home


def test_an_installation_without_rules_is_still_refused(tmp_path):
    home = rules_only_home(tmp_path / "k")
    manifest = json.loads((home / "manifest.json").read_text())
    del manifest["files"]["scenarios.xml"]
    (home / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValidatorUnavailable, match="missing or changed"):
        validator_home(configured=str(home))


# --- selection ------------------------------------------------------------------


def test_auto_keeps_kosit_where_it_is_installed(tmp_path, with_saxon):
    home = validator_home(configured=str(fake_kosit_home(tmp_path / "k")))
    assert select_backend({}, home) == "kosit"
    assert select_backend({"VALIDATOR_BACKEND": "auto"}, home) == "kosit"
    assert select_backend({"VALIDATOR_BACKEND": "python"}, home) == "python"


def test_auto_validates_a_rules_only_installation_without_java(tmp_path, with_saxon):
    home = validator_home(configured=str(rules_only_home(tmp_path / "k")))
    assert select_backend({}, home) == "python"
    # A daemon brings its own validator, so the local jar is not needed for it.
    assert select_backend({"KOSIT_URL": "http://127.0.0.1:8081"}, home) == "kosit"


def test_a_backend_that_cannot_run_is_never_exchanged(tmp_path, without_saxon):
    rules = validator_home(configured=str(rules_only_home(tmp_path / "rules")))
    with pytest.raises(ValidatorUnavailable, match=r"django-xrechnung\[validator\]"):
        select_backend({}, rules)
    with pytest.raises(ValidatorUnavailable, match="without the KoSIT validator"):
        select_backend({"VALIDATOR_BACKEND": "kosit"}, rules)
    full = validator_home(configured=str(fake_kosit_home(tmp_path / "full")))
    with pytest.raises(ValidatorUnavailable, match="SaxonC-HE"):
        select_backend({"VALIDATOR_BACKEND": "python"}, full)
    # Java-backed validation is unaffected by the missing library.
    assert select_backend({}, full) == "kosit"


def test_an_unknown_backend_is_a_configuration_error(tmp_path):
    home = validator_home(configured=str(fake_kosit_home(tmp_path / "k")))
    with pytest.raises(ImproperlyConfigured, match="VALIDATOR_BACKEND"):
        select_backend({"VALIDATOR_BACKEND": "saxon"}, home)


def test_the_label_names_the_engine_that_judged():
    assert validator_label({"backend": "kosit"}) == kosit.VALIDATOR_LABEL
    # Evidence written before backends existed came from KoSIT.
    assert validator_label({}) == kosit.VALIDATOR_LABEL
    label = validator_label({"backend": "python", "validator": "SaxonC-HE 13.1.1"})
    assert label == f"SaxonC-HE 13.1.1; XRechnung {kosit.RULES_VERSION}"
    assert "KoSIT" not in label and len(label) <= 100


# --- issuance wiring ------------------------------------------------------------


@pytest.mark.django_db
def test_issuance_runs_the_java_free_command(invoice, tmp_path, monkeypatch, with_saxon):
    from django_xrechnung.services import calculate_totals
    from django_xrechnung.snapshot import freeze_invoice
    from django_xrechnung.ubl import render_ubl

    home = rules_only_home(tmp_path / "k")
    lines = list(invoice.line_items.all())
    xml = render_ubl(freeze_invoice(invoice, lines, calculate_totals(lines)))
    seen = []

    def run_bounded(command, *, seconds, output_bytes):
        seen.append(command)
        output = Path(command[command.index("-o") + 1])
        (output / "invoice-report.xml").write_bytes(ACCEPTED)
        return 0, b"", b""

    monkeypatch.setattr("django_xrechnung.validation.run_bounded", run_bounded)
    result = validate_generated(
        xml,
        syntax="ubl",
        profile=XRECHNUNG_PROFILE,
        # A configured daemon and Java are both ignored by this backend.
        settings={
            "KOSIT_HOME": str(home),
            "VALIDATOR_BACKEND": "python",
            "KOSIT_URL": "http://127.0.0.1:1",
            "JAVA_BIN": "java-that-is-not-installed",
        },
    )
    assert result.validation_state == "accepted"
    assert result.evidence["backend"] == "python"
    assert result.evidence["validator"] == "SaxonC-HE 13.1.1"
    assert result.evidence["transport"] == "cli"
    prepared = scenario_repository(validator_home(configured=str(home)), "xrechnung")
    (command,) = seen
    assert command == schematron_command(
        scenarios=prepared.config,
        repository=prepared.repository,
        source=Path(command[-1]),
        output=Path(command[command.index("-o") + 1]),
    )
    assert "java-that-is-not-installed" not in command


# --- checks and commands --------------------------------------------------------


def ids(messages):
    return {message.id for message in messages}


def test_checks_do_not_ask_a_java_free_setup_for_java(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    settings.DJANGO_XRECHNUNG = {
        "KOSIT_HOME": str(rules_only_home(tmp_path / "k")),
        "JAVA_BIN": "java-that-is-not-installed",
    }
    assert "django_xrechnung.W002" not in ids(check_environment(None))
    # A configured veraPDF runs on Java, whatever validates the XML...
    jar = tmp_path / "verapdf.jar"
    jar.write_bytes(b"jar")
    settings.DJANGO_XRECHNUNG["VERAPDF_JAR"] = str(jar)
    assert "django_xrechnung.W002" in ids(check_environment(None))
    # ...unless hybrid output is told to do without it.
    settings.DJANGO_XRECHNUNG["PDFA_CHECK"] = "structural"
    assert "django_xrechnung.W002" not in ids(check_environment(None))


def test_checks_do_not_read_a_broken_path_as_a_java_free_setup(
    settings, tmp_path, monkeypatch
):
    import importlib.util

    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    settings.DJANGO_XRECHNUNG = {
        "KOSIT_HOME": str(tmp_path / "mistyped"),
        "JAVA_BIN": "java-that-is-not-installed",
    }
    found = ids(check_environment(None))
    # The path is the problem. Nothing about it says the Java-free backend was
    # chosen, so Java is still asked for and SaxonC-HE is not.
    assert "django_xrechnung.E005" in found
    assert "django_xrechnung.W002" in found
    assert "django_xrechnung.W003" not in found


def test_checks_report_a_missing_library_and_an_unknown_backend(
    settings, tmp_path, monkeypatch
):
    import importlib.util

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(rules_only_home(tmp_path / "k"))}
    assert "django_xrechnung.W003" in ids(check_environment(None))
    settings.DJANGO_XRECHNUNG["VALIDATOR_BACKEND"] = "saxon"
    messages = check_environment(None)
    assert [m.id for m in messages if isinstance(m, Error)] == ["django_xrechnung.E009"]


def doctor(*args):
    out = StringIO()
    call_command("xrechnung_doctor", *args, stdout=out, stderr=StringIO())
    return out.getvalue()


def test_doctor_passes_a_java_free_setup_without_java(
    settings, tmp_path, monkeypatch, with_saxon
):
    import subprocess

    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kw: subprocess.CompletedProcess(command, 0, b"", b""),
    )
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(rules_only_home(tmp_path / "k"))}
    report = doctor("--skip-pdf")
    assert "Everything needed is in place" in report
    assert "Java-free, SaxonC-HE 13.1.1" in report
    assert "not needed by the Java-free backend" in report
    assert "KoSIT 1.6.3" not in report


def test_doctor_reports_a_library_that_does_not_load(
    settings, tmp_path, monkeypatch, with_saxon
):
    import subprocess

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kw: subprocess.CompletedProcess(
            command, 1, b"", b"Traceback\nImportError: libsaxon.so: cannot open\n"
        ),
    )
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(rules_only_home(tmp_path / "k"))}
    out = StringIO()
    with pytest.raises(CommandError):
        call_command("xrechnung_doctor", "--skip-pdf", stdout=out, stderr=StringIO())
    assert "SaxonC-HE does not load: ImportError: libsaxon.so" in out.getvalue()


def test_doctor_reports_a_backend_that_cannot_run(settings, tmp_path, without_saxon):
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(rules_only_home(tmp_path / "k"))}
    out = StringIO()
    with pytest.raises(CommandError):
        call_command("xrechnung_doctor", "--skip-pdf", stdout=out, stderr=StringIO())
    assert "django-xrechnung[validator]" in out.getvalue()


def test_no_daemon_is_prepared_for_a_rules_only_installation(settings, tmp_path):
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(rules_only_home(tmp_path / "k"))}
    with pytest.raises(CommandError, match="no validator to start"):
        call_command("xrechnung_scenarios", str(tmp_path / "scenarios"))
    assert not (tmp_path / "scenarios").exists()


def test_a_jar_the_manifest_does_not_vouch_for_is_not_a_validator(
    settings, tmp_path, with_saxon
):
    home = rules_only_home(tmp_path / "k")
    (home / kosit.JAR_NAME).write_bytes(b"dropped in, never checked")
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(home)}
    assert select_backend({}, validator_home(configured=str(home))) == "python"
    with pytest.raises(CommandError, match="no validator to start"):
        call_command("xrechnung_scenarios", str(tmp_path / "scenarios"))


def test_child_processes_start_on_python_under_an_embedding_server(
    tmp_path, monkeypatch
):
    import sys

    from django_xrechnung.bounded import python_executable

    assert python_executable() == sys.executable
    (tmp_path / "bin").mkdir()
    interpreter = tmp_path / "bin" / "python3"
    interpreter.write_bytes(b"")
    # uWSGI reports its own binary, which cannot run `-m`.
    monkeypatch.setattr(sys, "executable", "/usr/bin/uwsgi")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    assert python_executable() == str(interpreter)
    assert schematron_command(
        scenarios="s", repository="r", source="x", output="o"
    )[0] == str(interpreter)


@pytest.mark.saxon
@pytest.mark.skipif(
    not __import__("sys").platform.startswith("linux"),
    reason="RLIMIT_DATA bounds private mappings on Linux only",
)
def test_the_java_free_validator_is_memory_bound_on_a_receipt(monkeypatch):
    """The cap is applied, it leaves room for a real invoice, and it binds."""
    from django_xrechnung import inbound_processing

    valid = (Path(__file__).parent / "fixtures" / "valid_invoice.xml").read_bytes()
    result = validate_document(valid, settings=backend_settings("python"))
    assert result.validation_state == "accepted", result.findings
    # Far too little for the engine to start: no verdict, never a rejection.
    monkeypatch.setattr(inbound_processing, "VALIDATOR_MEMORY_BYTES", 16 * 1024 * 1024)
    result = validate_document(valid, settings=backend_settings("python"))
    assert result.validation_state == "unavailable", result.findings


# --- the real engine ------------------------------------------------------------


def backend_settings(backend):
    return {
        "KOSIT_HOME": os.environ["KOSIT_HOME"],
        "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
        "VALIDATOR_BACKEND": backend,
        "VALIDATOR_TIMEOUT": int(os.environ.get("XRECHNUNG_TEST_VALIDATOR_TIMEOUT", "60")),
    }


def verdict(report):
    """What a report decides: the assessment, each step, and every rule message."""
    root = etree.fromstring(report)
    assessment = root.find(f"{{{REPORT_NS}}}assessment")
    messages = [
        (message.get("code"), message.get("level"), message.get("xpathLocation"))
        for message in root.iter(f"{{{REPORT_NS}}}message")
        # Schema messages are worded by the schema processor: Xerces for KoSIT,
        # libxml2 here. Whether the schema step passed is compared below.
        if message.get("id", "").startswith("val-sch")
    ]
    steps = [
        (step.get("id"), step.get("valid"))
        for step in root.iter(f"{{{REPORT_NS}}}validationStepResult")
    ]
    return (
        root.get("valid"),
        etree.QName(assessment[0]).localname,
        steps,
        sorted(messages, key=repr),
    )


@pytest.mark.saxon
@pytest.mark.parametrize("case", VALIDATED, ids=lambda case: case["file"])
def test_corpus_verdicts_without_java(case):
    result = validate_document(
        (CORPUS / case["file"]).read_bytes(), settings=backend_settings("python")
    )
    assert result.validation_state == case["expected_state"], result.findings
    assert result.evidence["backend"] == "python"
    assert result.evidence["validator"].startswith("SaxonC-HE ")
    root = etree.fromstring(result.report)
    engine = root.findtext(f"{{{REPORT_NS}}}engine/{{{REPORT_NS}}}name")
    # The report says what produced it, and never claims to be a KoSIT run.
    assert engine.startswith("django-xrechnung ") and "KoSIT" not in engine
    if case["file"] == "rejected-cii.xml":
        assert b"BR-CO-16" in result.report
    if case["file"] == "xrechnung-cii.xml":
        # Only a warning in the Schematron output: the scenario's customLevel makes
        # it an error, so a backend that ignored those overrides would accept this.
        assert b"CII-SR-465" in result.report


@pytest.mark.saxon
@pytest.mark.kosit
@pytest.mark.parametrize("case", VALIDATED, ids=lambda case: case["file"])
def test_both_backends_reach_the_same_verdict(case):
    if not (Path(os.environ["KOSIT_HOME"]) / kosit.JAR_NAME).is_file():
        pytest.skip("KOSIT_HOME holds the rules only; nothing to compare against")
    data = (CORPUS / case["file"]).read_bytes()
    java = validate_document(data, settings=backend_settings("kosit"))
    python = validate_document(data, settings=backend_settings("python"))
    assert java.evidence["backend"] == "kosit"
    assert python.evidence["backend"] == "python"
    assert python.validation_state == java.validation_state
    assert verdict(python.report) == verdict(java.report)
    assert python.findings == java.findings
    # Both read the same scenario configuration.
    assert python.evidence["scenario_sha256"] == java.evidence["scenario_sha256"]


@pytest.mark.saxon
@pytest.mark.parametrize(
    ("change", "finding"),
    [
        # Fails the schema; the business rules are then not run at all.
        (
            lambda xml: xml.replace(
                b"<cbc:IssueDate>", b"<cbc:Bogus>x</cbc:Bogus><cbc:IssueDate>", 1
            ),
            "Bogus",
        ),
        # Schema-valid, but breaks a business rule.
        (
            lambda xml: xml.replace(
                b"<cbc:BuyerReference>04011000-12345-03</cbc:BuyerReference>", b"", 1
            ),
            "BR-DE-15",
        ),
    ],
    ids=["schema", "business-rule"],
)
def test_a_defective_ubl_invoice_is_rejected_without_java(change, finding):
    valid = (Path(__file__).parent / "fixtures" / "valid_invoice.xml").read_bytes()
    assert validate_document(
        valid, settings=backend_settings("python")
    ).validation_state == "accepted"
    broken = change(valid)
    assert broken != valid
    result = validate_document(broken, settings=backend_settings("python"))
    assert result.validation_state == "rejected"
    assert any(finding in f for f in result.findings), result.findings


@pytest.mark.saxon
def test_an_engine_failure_is_never_a_verdict(tmp_path):
    """A stylesheet the engine cannot use leaves no report: unavailable, not rejected."""
    home = validator_home(configured=os.environ["KOSIT_HOME"])
    prepared = scenario_repository(home, "xrechnung")
    broken = tmp_path / "scenarios.xml"
    # Points every Schematron step outside the repository, which KoSIT also refuses.
    broken.write_bytes(
        prepared.config.read_bytes().replace(
            b"resources/xrechnung/", b"../outside/xrechnung/"
        )
    )
    source = tmp_path / "invoice.xml"
    shutil.copyfile(Path(__file__).parent / "fixtures" / "valid_invoice.xml", source)
    limits = validation_limits({})
    code, _, diagnostics = run_bounded(
        schematron_command(
            scenarios=broken,
            repository=prepared.repository,
            source=source,
            output=tmp_path,
        ),
        seconds=limits["seconds"],
        output_bytes=limits["output_bytes"],
    )
    assert code != 0 and b"not in the repository" in diagnostics
    with pytest.raises(ProcessingFailure, match="no report"):
        read_report(tmp_path, limits["report_bytes"])


@pytest.mark.saxon
def test_a_document_type_declaration_never_reaches_saxon(tmp_path):
    """Called directly, as the receipt pipeline refuses such a document earlier."""
    home = validator_home(configured=os.environ["KOSIT_HOME"])
    prepared = scenario_repository(home, "xrechnung")
    secret = tmp_path / "secret.txt"
    secret.write_text("do-not-disclose")
    valid = (Path(__file__).parent / "fixtures" / "valid_invoice.xml").read_bytes()
    declaration = f'<!DOCTYPE x [<!ENTITY e SYSTEM "{secret.as_uri()}">]>'.encode()
    start = valid.index(b"<", valid.index(b"?>")) if valid.startswith(b"<?xml") else 0
    source = tmp_path / "invoice.xml"
    source.write_bytes(
        (valid[:start] + declaration + valid[start:]).replace(
            b"<cbc:Note>", b"<cbc:Note>&e;", 1
        )
    )
    limits = validation_limits({})
    code, _, _ = run_bounded(
        schematron_command(
            scenarios=prepared.config,
            repository=prepared.repository,
            source=source,
            output=tmp_path,
        ),
        seconds=limits["seconds"],
        output_bytes=limits["output_bytes"],
    )
    report = read_report(tmp_path, limits["report_bytes"])
    assert code == 0 and b"do-not-disclose" not in report
    with pytest.raises(ValidationError):
        assess_report(report, code)
    assert b"DTD and entity declarations are not supported" in report


@pytest.mark.saxon
@pytest.mark.django_db
def test_an_invoice_is_issued_without_java(invoice, accountant, settings):
    from django_xrechnung.services import finalize_invoice

    settings.DJANGO_XRECHNUNG = {
        **backend_settings("python"),
        "JAVA_BIN": "java-that-is-not-installed",
    }
    finished = finalize_invoice(invoice, actor=accountant)
    assert finished.status == finished.Status.FINALIZED
    assert finished.validator_version.startswith("SaxonC-HE ")
    assert finished.validator_version.endswith(f"XRechnung {kosit.RULES_VERSION}")
    assert finished.evidence["validation"]["backend"] == "python"
