"""Explicit receipt routes; schema and business rules are always paired."""

import copy
import json
import shutil
from importlib.metadata import PackageNotFoundError, version
from importlib.resources import files

from lxml import etree

from .kosit import digest
from .kosit_runner import ValidatorUnavailable

# One definition for the identifier UBL emits and inbound routing matches.
from .ubl import CUSTOMIZATION_ID as XRECHNUNG_PROFILE

FACTURX_VERSION = "6.8"
FACTURX_PROFILES = {
    "urn:factur-x.eu:1p0:minimum": "minimum",
    "urn:factur-x.eu:1p0:basicwl": "basicwl",
    "urn:cen.eu:en16931:2017#compliant#urn:factur-x.eu:1p0:basic": "basic",
    "urn:cen.eu:en16931:2017": "en16931",
    "urn:cen.eu:en16931:2017#conformant#urn:factur-x.eu:1p0:extended": "extended",
}


def route(syntax, profile):
    if (
        syntax in {"ubl_invoice", "ubl_credit_note", "cii"}
        and profile == XRECHNUNG_PROFILE
    ):
        return "xrechnung"
    if syntax == "cii":
        return FACTURX_PROFILES.get(profile)
    return None


def facturx_scenario(home, destination, profile):
    """Use pinned local Factur-X XSD + Schematron with KoSIT's report engine."""
    try:
        if version("factur-x") != FACTURX_VERSION:
            raise ValueError("Wrong Factur-X dependency version")
        root = files("facturx").joinpath("xsd_and_schematron")
        manifest_path = files("django_xrechnung").joinpath("facturx_rules.json")
        manifest = json.loads(manifest_path.read_text())
        for name, checksum in manifest.items():
            if digest(root.joinpath(name)) != checksum:
                raise ValueError("Modified Factur-X rules")
    except (PackageNotFoundError, ImportError, OSError, ValueError) as exc:
        raise ValidatorUnavailable(
            "Install django-xrechnung[inbound] with the pinned Factur-X rules."
        ) from exc

    ns = {"s": "http://www.xoev.de/de/validator/framework/1/scenarios"}
    tree = etree.parse(str(home / "scenarios.xml"))
    candidates = tree.findall("s:scenario", ns)
    # Reuse only the generic CII report configuration, never XRechnung CIUS rules.
    base = next(
        s for s in candidates if s.findtext("s:name", namespaces=ns) == "EN16931 (CII)"
    )
    scenario = copy.deepcopy(base)
    for item in candidates:
        tree.getroot().remove(item)
    tree.getroot().insert(
        list(tree.getroot()).index(tree.find("s:noScenarioReport", ns)), scenario
    )
    level = FACTURX_PROFILES[profile]
    scenario.find(
        "s:name", ns
    ).text = f"Factur-X 1.09 {level} (factur-x {FACTURX_VERSION})"
    scenario.find("s:match", ns).text = (
        "exists(/rsm:CrossIndustryInvoice[rsm:ExchangedDocumentContext/"
        "ram:GuidelineSpecifiedDocumentContextParameter/ram:ID = '" + profile + "'])"
    )
    directory = root.joinpath(f"facturx-{level}")
    # KoSIT deliberately refuses resources outside its repository. Build a small
    # private repository from verified assets; never change the installation.
    shutil.copytree(directory, destination.parent / f"facturx-{level}")
    reports = destination.parent / "resources"
    reports.mkdir()
    for name in ("xrechnung-report.xsl", "default-report.xsl"):
        shutil.copyfile(home / "resources" / name, reports / name)
    scenario.find(
        "s:validateWithXmlSchema/s:resource/s:location", ns
    ).text = f"facturx-{level}/Factur-X_{level.upper()}.xsd"
    scenario.find(
        "s:validateWithSchematron/s:resource/s:location", ns
    ).text = f"facturx-{level}/Factur-X_1.09_{level.upper()}.xsl"
    # KoSIT resolves all resources within this private repository (-r).
    tree.write(str(destination), encoding="utf-8", xml_declaration=True)
    return {
        "profile_rules": f"Factur-X 1.09/{level}",
        "facturx_version": FACTURX_VERSION,
        "profile_manifest_sha256": digest(manifest_path),
        "scenario_sha256": digest(destination),
    }
