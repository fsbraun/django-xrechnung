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

from .kosit import PEPPOL_DIRECTORY, PEPPOL_VERSION, digest
from .kosit_runner import ValidatorUnavailable
from .profiles import PEPPOL_ID as PEPPOL_PROFILE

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
    # Peppol BIS Billing is UBL only. Its CIUS identifier is matched exactly: an
    # extension that merely starts with it has rules the pinned set does not hold.
    if syntax in {"ubl_invoice", "ubl_credit_note"} and profile == PEPPOL_PROFILE:
        return "peppol"
    if syntax == "cii":
        return FACTURX_PROFILES.get(profile)
    return None


NS = {"s": "http://www.xoev.de/de/validator/framework/1/scenarios"}
MERGED_CONFIG = "scenarios-all.xml"
XRECHNUNG_CONFIG = "scenarios-xrechnung.xml"
PEPPOL_CONFIG = "scenarios-peppol.xml"
XRECHNUNG_LITERAL = "'" + XRECHNUNG_PROFILE + "'"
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


def selects_xrechnung(scenario):
    """Whether a stock scenario matches the XRechnung profile identifier exactly.

    The Extension and CVD identifiers begin with the plain one, so the quoted literal
    is what separates an exact match from a longer identifier that merely starts the
    same way. ``route()`` never sends those longer profiles to the validator.
    """
    return XRECHNUNG_LITERAL in (scenario.findtext("s:match", namespaces=NS) or "")


def _write_config(home, destination, profiles, *, keep=None):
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
    # The cloned generic CII scenario matches the plain EN 16931 profile, which is
    # exactly what a generated Factur-X EN 16931 scenario matches. KoSIT requires a
    # unique match and reports that no scenario applied when two do, so the
    # superseded original is dropped rather than merely ordered after.
    retained = [s for s in existing if keep and keep(s) and s is not base]
    for scenario in existing:
        if scenario not in retained:
            root.remove(scenario)
    anchor = retained[0] if retained else root.find("s:noScenarioReport", NS)
    position = list(root).index(anchor)
    for scenario in generated:
        root.insert(position, scenario)
        position += 1
    destination.unlink(missing_ok=True)
    tree.write(str(destination), encoding="utf-8", xml_declaration=True)
    return destination


def has_peppol(home):
    """Whether the verified installation holds the Peppol configuration.

    An installation made before Peppol was pinned holds none; its manifest, which
    ``validator_home`` has checked, is what says so.
    """
    try:
        manifest = json.loads((home / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return manifest.get("peppol") == PEPPOL_VERSION and (
        f"{PEPPOL_DIRECTORY}/scenarios.xml" in manifest.get("files", {})
    )


def peppol_scenarios(home):
    """The Peppol scenarios, their resources relocated into ``PEPPOL_DIRECTORY``.

    KoSIT's Peppol configuration names its resources relative to its own root,
    which is ``peppol/`` inside the installation and the repository alike.
    """
    tree = etree.parse(
        str(home / PEPPOL_DIRECTORY / "scenarios.xml"),
        etree.XMLParser(resolve_entities=False, no_network=True),
    )
    for location in tree.getroot().iter(f"{{{NS['s']}}}location"):
        location.text = f"{PEPPOL_DIRECTORY}/{location.text.strip()}"
    return tree


def _write_peppol_config(home, destination):
    tree = peppol_scenarios(home)
    destination.unlink(missing_ok=True)
    tree.write(str(destination), encoding="utf-8", xml_declaration=True)
    return destination


def _add_peppol(home, config):
    """Insert the Peppol scenarios into a written configuration, before its default."""
    tree = etree.parse(
        str(config), etree.XMLParser(resolve_entities=False, no_network=True)
    )
    root = tree.getroot()
    position = list(root).index(root.find("s:noScenarioReport", NS))
    for scenario in peppol_scenarios(home).getroot().findall("s:scenario", NS):
        root.insert(position, scenario)
        position += 1
    config.unlink()
    tree.write(str(config), encoding="utf-8", xml_declaration=True)
    return config


def build_repository(home, destination, rules=None):
    """Write the mirror and every route's configuration into ``destination``.

    Exposed so a long-lived validator can be started from a durable directory:
    ``scenario_repository()`` keeps its own copy only for the life of the process.
    Returns {route: scenario configuration digest}.
    """
    if rules is None:
        try:
            rules, _ = facturx_rules()
        except ValidatorUnavailable:
            rules = None
    destination.mkdir(parents=True, exist_ok=True)
    _mirror(home, destination)
    # Only the three scenarios route() can select; the stock configuration also
    # compiles the Extension, CVD and generic EN 16931 rules, which no document
    # reaching the validator can ever match.
    configs = {
        "xrechnung": digest(
            _write_config(
                home, destination / XRECHNUNG_CONFIG, {}, keep=selects_xrechnung
            )
        )
    }
    peppol = has_peppol(home)
    if peppol:
        configs["peppol"] = digest(
            _write_peppol_config(home, destination / PEPPOL_CONFIG)
        )
    if rules is None:
        if peppol:
            # Without Factur-X there is no merged configuration to extend, so the
            # one a long-lived validator loads is XRechnung's plus Peppol's.
            merged = _write_config(
                home, destination / MERGED_CONFIG, {}, keep=selects_xrechnung
            )
            configs["all"] = digest(_add_peppol(home, merged))
        return configs
    for level in FACTURX_PROFILES.values():
        target = destination / f"facturx-{level}"
        if not target.exists():
            shutil.copytree(rules.joinpath(f"facturx-{level}"), target)
    for profile, level in FACTURX_PROFILES.items():
        configs[level] = digest(
            _write_config(
                home, destination / f"scenarios-{level}.xml", {profile: level}
            )
        )
    merged = _write_config(
        home,
        destination / MERGED_CONFIG,
        FACTURX_PROFILES,
        keep=lambda scenario: True,
    )
    configs["all"] = digest(_add_peppol(home, merged) if peppol else merged)
    return configs


def _repository(home):
    """Build once per installation: the mirror and one configuration per route.

    KoSIT compiles every scenario's Schematron when it starts, so each route gets the
    smallest configuration that can serve it. ``MERGED_CONFIG`` additionally holds all
    of them at once, for a long-lived validator instance that pays that cost once.
    The Factur-X rule sets are optional: without them only the XRechnung route exists.
    """
    try:
        rules, manifest_path = facturx_rules()
    except ValidatorUnavailable:
        rules = manifest_path = None
    key = (
        str(home),
        digest(home / "manifest.json"),
        FACTURX_VERSION if rules is not None else "",
        digest(manifest_path) if manifest_path is not None else "",
    )
    with _LOCK:
        if key not in _REPOSITORIES:
            holder = tempfile.TemporaryDirectory(prefix="xrechnung-scenarios-")
            repository = Path(holder.name)
            configs = build_repository(home, repository, rules)
            # The handle keeps the repository alive for the life of the process.
            _REPOSITORIES[key] = (
                holder,
                repository,
                configs,
                digest(manifest_path) if manifest_path is not None else "",
            )
    _, repository, configs, manifest_sha256 = _REPOSITORIES[key]
    return repository, configs, manifest_sha256


def scenario_repository(home, selected):
    """Scenarios for one route, prepared once per installation and reused.

    KoSIT deliberately refuses resources outside its repository (-r), so one is built
    from verified assets instead of copying rule sets on every validation, and the
    installation itself is never modified.
    """
    # Fail with the actionable message before preparing any files.
    if selected == "peppol":
        if not has_peppol(home):
            raise ValidatorUnavailable(
                "The validator installation in KOSIT_HOME has no Peppol rules; it "
                "predates them. Install a new one with python -m "
                "django_xrechnung.kosit and point KOSIT_HOME at it."
            )
    elif selected != "xrechnung":
        facturx_rules()
    repository, configs, manifest_sha256 = _repository(home)
    if selected == "xrechnung":
        return Scenarios(
            repository / XRECHNUNG_CONFIG,
            repository,
            {"repository": "prepared", "scenario_sha256": configs["xrechnung"]},
        )
    if selected == "peppol":
        return Scenarios(
            repository / PEPPOL_CONFIG,
            repository,
            {
                "repository": "prepared",
                "profile_rules": f"Peppol BIS Billing {PEPPOL_VERSION}",
                "scenario_sha256": configs["peppol"],
            },
        )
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
            "peppol_version": PEPPOL_VERSION if "peppol" in configs else "",
            "profile_manifest_sha256": manifest_sha256,
            "scenario_sha256": configs["all"],
        },
    )
