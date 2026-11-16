"""One prepared repository serves every pinned validation route."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest
from lxml import etree

from django_xrechnung.inbound_profiles import (
    FACTURX_PROFILES,
    NS,
    merged_scenarios,
    scenario_repository,
)
from django_xrechnung.kosit import JAR_NAME, digest
from django_xrechnung.validation import validator_home
from tests.validation_helpers import require_validator_jar

REPORT_NS = {"rep": "http://www.xoev.de/de/validator/varl/1", **NS}
CORPUS = Path("tests/fixtures")


@pytest.fixture
def home():
    configured = os.environ.get("KOSIT_HOME")
    if not configured:
        pytest.skip("Set KOSIT_HOME to exercise the scenario repository")
    return validator_home(configured=configured)


def names(config):
    root = etree.parse(str(config)).getroot()
    return [s.findtext("s:name", namespaces=NS) for s in root.findall("s:scenario", NS)]


def test_per_route_configs_hold_exactly_one_scenario(home):
    """KoSIT compiles every scenario at startup, so a route carries only its own."""
    for level in FACTURX_PROFILES.values():
        scenarios = scenario_repository(home, level)
        assert names(scenarios.config) == [f"Factur-X 1.09 {level} (factur-x 6.8)"]
        assert scenarios.evidence["profile_rules"] == f"Factur-X 1.09/{level}"


def test_xrechnung_config_holds_exactly_the_selectable_scenarios(home):
    """Drift guard: the configuration must match what route() can actually select.

    The stock configuration also compiles XRechnung Extension, CVD and generic
    EN 16931 rules. route() returns None for those profiles, so no document reaching
    the validator can ever match them and compiling them costs every invocation.
    """
    import re

    from django_xrechnung.inbound_profiles import route, selects_xrechnung

    config = scenario_repository(home, "xrechnung").config
    assert names(config) == [
        "EN16931 XRechnung (UBL Invoice)",
        "EN16931 XRechnung (UBL CreditNote)",
        "EN16931 XRechnung (CII)",
    ]
    roots = {
        "invoice:Invoice": "ubl_invoice",
        "creditnote:CreditNote": "ubl_credit_note",
        "rsm:CrossIndustryInvoice": "cii",
    }
    stock = etree.parse(str(home / "scenarios.xml")).getroot()
    checked = 0
    for scenario in stock.findall("s:scenario", NS):
        match = scenario.findtext("s:match", namespaces=NS)
        profile = re.search(r"'([^']+)'", match).group(1)
        syntax = next(v for k, v in roots.items() if k in match)
        # Kept exactly when route() can send a document to it, and never otherwise.
        assert (route(syntax, profile) == "xrechnung") is selects_xrechnung(scenario)
        checked += 1
    assert checked == len(stock.findall("s:scenario", NS)) > 3


def test_merged_config_covers_every_route_without_an_ambiguous_match(home):
    """KoSIT reports that no scenario applied when two of them match a document."""
    merged = merged_scenarios(home)
    selected = names(merged.config)
    assert "EN16931 XRechnung Extension (CII)" in selected  # merged keeps the rest
    for level in FACTURX_PROFILES.values():
        assert f"Factur-X 1.09 {level} (factur-x 6.8)" in selected
    # Superseded by the generated Factur-X EN 16931 scenario, which matches the same
    # profile identifier; keeping both makes every plain EN 16931 CII document fail.
    assert "EN16931 (CII)" not in selected
    assert "EN16931 XRechnung (UBL Invoice)" in selected
    assert "EN16931 XRechnung (CII)" in selected
    assert len(selected) == len(set(selected))


def test_repository_is_prepared_once_and_never_touches_the_installation(home):
    before = digest(home / "manifest.json")
    scenarios = digest(home / "scenarios.xml")
    first = merged_scenarios(home)
    second = scenario_repository(home, "basic")
    assert first.repository == second.repository  # one repository, reused
    assert digest(home / "manifest.json") == before
    assert digest(home / "scenarios.xml") == scenarios

    # The mirror must resolve every resource the stock scenarios reference. Only
    # scenarios.xml is absent: generated configurations stand in for it, and writing
    # through a hard link would have altered the installation.
    manifest = json.loads((home / "manifest.json").read_text())["files"]
    mirrored = {n: v for n, v in manifest.items() if n != "scenarios.xml"}
    missing = [n for n in mirrored if not (first.repository / n).is_file()]
    differing = [n for n in mirrored if digest(first.repository / n) != mirrored[n]]
    assert (missing, differing) == ([], [])
    assert not (first.repository / "scenarios.xml").exists()


@pytest.mark.kosit
def test_one_instance_selects_the_right_scenario_for_every_route(home):
    """The merged configuration is what a single long-lived validator would load."""
    require_validator_jar(home)
    merged = merged_scenarios(home)
    documents = [CORPUS / "valid_invoice.xml"] + sorted(
        (CORPUS / "inbound").glob("*.xml")
    )
    with tempfile.TemporaryDirectory() as output:
        subprocess.run(
            [
                os.environ.get("JAVA_BIN", "java"),
                "-Xmx512m",
                "-jar",
                str(home / JAR_NAME),
                "-s",
                str(merged.config),
                "-r",
                str(merged.repository),
                "-o",
                output,
                *map(str, documents),
            ],
            capture_output=True,
            timeout=600,
        )
        matched = {}
        for document in documents:
            report = Path(output) / f"{document.stem}-report.xml"
            root = etree.parse(str(report)).getroot()
            matched[document.name] = root.findtext(
                "rep:scenarioMatched/s:scenario/s:name", namespaces=REPORT_NS
            )
    assert matched["valid_invoice.xml"] == "EN16931 XRechnung (UBL Invoice)"
    assert matched["ubl-credit.xml"] == "EN16931 XRechnung (UBL CreditNote)"
    assert matched["xrechnung-cii-valid.xml"] == "EN16931 XRechnung (CII)"
    for level in FACTURX_PROFILES.values():
        assert matched[f"{level}.xml"] == f"Factur-X 1.09 {level} (factur-x 6.8)"
    assert matched["unsupported-profile.xml"] is None


def test_mirror_copies_when_hard_linking_is_not_possible(tmp_path, monkeypatch):
    """Repository and installation can sit on different filesystems."""
    from django_xrechnung import inbound_profiles
    from tests.validation_helpers import fake_kosit_home

    installation = fake_kosit_home(tmp_path / "install")

    def refuse(source, target):
        raise OSError("Invalid cross-device link")

    monkeypatch.setattr(inbound_profiles.os, "link", refuse)
    repository = tmp_path / "repository"
    repository.mkdir()
    inbound_profiles._mirror(installation, repository)
    assert (repository / "manifest.json").read_bytes() == (
        installation / "manifest.json"
    ).read_bytes()
    assert (repository / "resources" / "default-report.xsl").is_file()
    # Written separately, so the installation is never changed through a link.
    assert not (repository / "scenarios.xml").exists()
