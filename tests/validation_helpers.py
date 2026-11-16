"""Validation substitutes and a synthetic installation for non-validator tests."""

import json

from django_xrechnung.inbound_profiles import XRECHNUNG_PROFILE
from django_xrechnung.kosit import JAR_NAME, VALIDATOR_LABEL, digest
from django_xrechnung.validation import ValidationOutcome

SCENARIOS = f"""<?xml version="1.0" encoding="UTF-8"?>
<scenarios xmlns="http://www.xoev.de/de/validator/framework/1/scenarios"
           frameworkVersion="1.0.0">
  <name>Test scenarios</name>
  <scenario>
    <name>EN16931 XRechnung (UBL Invoice)</name>
    <namespace prefix="invoice">urn:oasis:names:specification:ubl:schema:xsd:Invoice-2</namespace>
    <match>exists(/invoice:Invoice/cbc:CustomizationID[ . = '{XRECHNUNG_PROFILE}'])</match>
    <validateWithXmlSchema><resource><name>x</name><location>a.xsd</location></resource></validateWithXmlSchema>
    <validateWithSchematron><resource><name>x</name><location>a.xsl</location></resource></validateWithSchematron>
    <createReport><resource><name>r</name><location>resources/xrechnung-report.xsl</location></resource></createReport>
  </scenario>
  <scenario>
    <name>EN16931 XRechnung Extension (UBL Invoice)</name>
    <namespace prefix="invoice">urn:oasis:names:specification:ubl:schema:xsd:Invoice-2</namespace>
    <match>exists(/invoice:Invoice/cbc:CustomizationID[ . = '{XRECHNUNG_PROFILE}#conformant#urn:x'])</match>
    <validateWithXmlSchema><resource><name>x</name><location>a.xsd</location></resource></validateWithXmlSchema>
    <validateWithSchematron><resource><name>x</name><location>a.xsl</location></resource></validateWithSchematron>
    <createReport><resource><name>r</name><location>resources/xrechnung-report.xsl</location></resource></createReport>
  </scenario>
  <scenario>
    <name>EN16931 (CII)</name>
    <namespace prefix="rsm">urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100</namespace>
    <match>exists(/rsm:CrossIndustryInvoice[ rsm:ExchangedDocumentContext/ram:GuidelineSpecifiedDocumentContextParameter/ram:ID/text() = 'urn:cen.eu:en16931:2017'])</match>
    <validateWithXmlSchema><resource><name>x</name><location>a.xsd</location></resource></validateWithXmlSchema>
    <validateWithSchematron><resource><name>x</name><location>a.xsl</location></resource></validateWithSchematron>
    <createReport><resource><name>r</name><location>resources/default-report.xsl</location></resource></createReport>
  </scenario>
  <noScenarioReport>
    <resource><name>Default Report</name><location>resources/default-report.xsl</location></resource>
  </noScenarioReport>
</scenarios>
"""


def fake_kosit_home(directory):
    """A synthetic installation that verifies and can be prepared into a repository.

    scenarios.xml is realistic rather than a stub, because the scenario repository
    parses it to build the per-route configurations.
    """
    directory.mkdir(parents=True, exist_ok=True)
    (directory / JAR_NAME).write_bytes(b"jar")
    (directory / "scenarios.xml").write_text(SCENARIOS, encoding="utf-8")
    resources = directory / "resources"
    resources.mkdir(exist_ok=True)
    for name in ("xrechnung-report.xsl", "default-report.xsl"):
        (resources / name).write_bytes(b"<xsl:stylesheet/>")
    files = {
        str(path.relative_to(directory)): digest(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.name != "manifest.json"
    }
    (directory / "manifest.json").write_text(
        json.dumps({"version": VALIDATOR_LABEL, "files": files}), encoding="utf-8"
    )
    return directory


def require_validator_jar(home):
    """Skip a test that starts the KoSIT validator itself on a rules-only home."""
    import pytest

    if not (home / JAR_NAME).is_file():
        pytest.skip("KOSIT_HOME holds the rules only; there is no validator to start")


def accepted_validation(xml, **kwargs):
    """Stand in for validate_generated(); accepts its keyword-only arguments."""
    return ValidationOutcome(
        validation_state="accepted",
        report=b"accepted-report",
        profile=XRECHNUNG_PROFILE,
        evidence={"test_substitute": True},
    )
