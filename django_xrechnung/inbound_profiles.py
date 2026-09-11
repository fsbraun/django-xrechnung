"""Explicit receipt routes; schema and business rules are always paired."""

import copy
import json
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from importlib.resources import files
from pathlib import Path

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


NS = {"s": "http://www.xoev.de/de/validator/framework/1/scenarios"}
MERGED_CONFIG = "scenarios-all.xml"
_REPOSITORIES = {}
_LOCK = threading.Lock()


@dataclass(frozen=True)
class Scenarios:
    """A validator configuration (-s) and the repository resolving it (-r)."""

    config: Path
    repository: Path
    evidence: dict


def facturx_rules():
    """Verify the pinned Factur-X dependency and rule set; return where they live."""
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
    return root, manifest_path


def _mirror(home, repository):
    """Hard-link the verified installation into the repository, copying if it must.

    scenarios.xml is deliberately excluded: generated configurations are written
    alongside it, and writing through a hard link would alter the installation.
    """
    for source in sorted(home.rglob("*")):
        relative = source.relative_to(home)
        if relative == Path("scenarios.xml"):
            continue
        target = repository / relative
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)


def _write_config(home, destination, profiles, *, keep_stock):
    """Write one configuration covering ``profiles``.

    The stock "EN16931 (CII)" scenario matches the plain EN 16931 profile, which is
    exactly what Factur-X EN 16931 declares. Generated scenarios therefore come
    first, so a Factur-X document is validated against the Factur-X rules and never
    against the generic or XRechnung CIUS configuration.
    """
    tree = etree.parse(str(home / "scenarios.xml"))
    root = tree.getroot()
    existing = root.findall("s:scenario", NS)
    # Reuse only the generic CII report configuration, never XRechnung CIUS rules.
    base = next(
        scenario
        for scenario in existing
        if scenario.findtext("s:name", namespaces=NS) == "EN16931 (CII)"
    )
    generated = []
    for profile, level in profiles.items():
        scenario = copy.deepcopy(base)
        scenario.find("s:name", NS).text = (
            f"Factur-X 1.09 {level} (factur-x {FACTURX_VERSION})"
        )
        scenario.find("s:match", NS).text = (
            "exists(/rsm:CrossIndustryInvoice[rsm:ExchangedDocumentContext/"
            "ram:GuidelineSpecifiedDocumentContextParameter/ram:ID = '" + profile + "'])"
        )
        scenario.find("s:validateWithXmlSchema/s:resource/s:location", NS).text = (
            f"facturx-{level}/Factur-X_{level.upper()}.xsd"
        )
        scenario.find("s:validateWithSchematron/s:resource/s:location", NS).text = (
            f"facturx-{level}/Factur-X_1.09_{level.upper()}.xsl"
        )
        generated.append(scenario)
    if keep_stock:
        # The cloned generic CII scenario matches the plain EN 16931 profile, which
        # is exactly what the generated Factur-X EN 16931 scenario matches. KoSIT
        # requires a unique match and reports that no scenario applied when two do,
        # so the superseded original is dropped rather than merely ordered after.
        root.remove(base)
        remaining = root.findall("s:scenario", NS)
        anchor = remaining[0] if remaining else root.find("s:noScenarioReport", NS)
        position = list(root).index(anchor)
    else:
        for scenario in existing:
            root.remove(scenario)
        position = list(root).index(root.find("s:noScenarioReport", NS))
    for scenario in generated:
        root.insert(position, scenario)
        position += 1
    destination.unlink(missing_ok=True)
    tree.write(str(destination), encoding="utf-8", xml_declaration=True)
    return destination


def _repository(home):
    """Build once per installation: the mirror, every rule set, and every config.

    KoSIT compiles each scenario's Schematron when it starts, so every route gets the
    smallest configuration that serves it. ``MERGED_CONFIG`` additionally holds all of
    them at once, for a long-lived validator instance that pays that cost only once.
    """
    rules, manifest_path = facturx_rules()
    key = (
        str(home),
        digest(home / "manifest.json"),
        FACTURX_VERSION,
        digest(manifest_path),
    )
    with _LOCK:
        if key not in _REPOSITORIES:
            holder = tempfile.TemporaryDirectory(prefix="xrechnung-scenarios-")
            repository = Path(holder.name)
            _mirror(home, repository)
            for level in FACTURX_PROFILES.values():
                shutil.copytree(
                    rules.joinpath(f"facturx-{level}"), repository / f"facturx-{level}"
                )
            configs = {}
            for profile, level in FACTURX_PROFILES.items():
                written = _write_config(
                    home,
                    repository / f"scenarios-{level}.xml",
                    {profile: level},
                    keep_stock=False,
                )
                configs[level] = digest(written)
            written = _write_config(
                home, repository / MERGED_CONFIG, FACTURX_PROFILES, keep_stock=True
            )
            configs["all"] = digest(written)
            # The handle keeps the repository alive for the life of the process.
            _REPOSITORIES[key] = (holder, repository, configs, digest(manifest_path))
    _, repository, configs, manifest_sha256 = _REPOSITORIES[key]
    return repository, configs, manifest_sha256


def scenario_repository(home, selected):
    """Scenarios for one route, built once per installation and reused.

    KoSIT deliberately refuses resources outside its repository (-r), so the Factur-X
    routes need one built from verified assets; it is now built once instead of on
    every validation, and the installation itself is never modified.
    """
    if selected == "xrechnung":
        # The installation already configures this route, and needs no extras.
        return Scenarios(
            home / "scenarios.xml", home, {"repository": "installation"}
        )
    repository, configs, manifest_sha256 = _repository(home)
    return Scenarios(
        repository / f"scenarios-{selected}.xml",
        repository,
        {
            "repository": "prepared",
            "profile_rules": f"Factur-X 1.09/{selected}",
            "facturx_version": FACTURX_VERSION,
            "profile_manifest_sha256": manifest_sha256,
            "scenario_sha256": configs[selected],
        },
    )


def merged_scenarios(home):
    """One configuration covering every pinned route, for a long-lived validator.

    Loading it costs roughly 2.5 seconds more than a single-route configuration,
    because KoSIT compiles every scenario's Schematron up front. That is why it is
    not used per invocation: it is meant for one instance serving many documents.
    """
    repository, configs, manifest_sha256 = _repository(home)
    return Scenarios(
        repository / MERGED_CONFIG,
        repository,
        {
            "repository": "merged",
            "facturx_version": FACTURX_VERSION,
            "profile_manifest_sha256": manifest_sha256,
            "scenario_sha256": configs["all"],
        },
    )
