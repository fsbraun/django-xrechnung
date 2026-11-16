"""Validate one document against prepared scenarios without Java.

    python -m django_xrechnung.schematron -s SCENARIOS -r REPOSITORY -o OUTPUT SOURCE

A drop-in for the KoSIT command line that ``kosit_runner.kosit_command`` builds: it
reads the same scenario configuration from the same repository and writes the same
VARL report, so ``kosit_runner.assess_report`` judges both alike. What differs is the
engine. KoSIT's own orchestration (pick the scenario, check the schema, run the
Schematron, hand the results to the report stylesheet) is done here, with libxml2
checking the schema and SaxonC-HE running the pinned stylesheets. The verdict is
still produced by the report stylesheet from the rules bundle, which is also what
applies each scenario's ``customLevel`` overrides.

This is a process entry point on purpose. Saxon is a large native library with its
own runtime, so it is loaded only here, never into a Django process, and the caller
bounds the run in time, output and file size exactly as it bounds the JVM.

Standalone: imports neither Django nor any other module of the package.
"""

import argparse
import base64
import copy
import hashlib
import sys
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

from lxml import etree

from . import __version__

S = "http://www.xoev.de/de/validator/framework/1/scenarios"
IN = "http://www.xoev.de/de/validator/framework/1/createreportinput"
SVRL = "http://purl.oclc.org/dsdl/svrl"
NS = {"s": S}
NSMAP = {"in": IN, "s": S, "svrl": SVRL}
# The interface version KoSIT 1.6.3 writes; the report stylesheet does not read it.
FRAMEWORK_VERSION = "1.0.2"
# A document that fails its schema hundreds of times is rejected by the first
# error. Listing them all would only push the report past its size limit, which the
# caller reports as an unavailable validator rather than as a rejected document.
MAX_SCHEMA_ERRORS = 100


def engine_name():
    """Named in every report, so one is never mistaken for a KoSIT validator run."""
    return (
        f"django-xrechnung {__version__}"
        f" (SaxonC-HE {version('saxonche')}, libxml2"
        f" {'.'.join(map(str, etree.LIBXML_VERSION))})"
    )


def _element(parent, namespace, name, text=None):
    child = etree.SubElement(parent, f"{{{namespace}}}{name}")
    if text is not None:
        child.text = text
    return child


def _resource(repository, step):
    """A step's resource inside the repository; KoSIT refuses anything outside it."""
    location = step.findtext("s:resource/s:location", namespaces=NS) or ""
    path = (repository / location).resolve()
    if repository not in path.parents or not path.is_file():
        raise ValueError(f"Scenario resource is not in the repository: {location}")
    return path


def _parse(data):
    """The document as a tree, or the reason it cannot be validated at all."""
    try:
        tree = etree.fromstring(
            data,
            etree.XMLParser(
                resolve_entities=False,
                load_dtd=False,
                no_network=True,
                huge_tree=False,
            ),
        ).getroottree()
    except etree.XMLSyntaxError as exc:
        return None, f"The document is not well-formed XML: {exc}"
    if tree.docinfo.doctype:
        # Saxon parses the document again and would resolve what libxml2 was told
        # to leave alone, so a document type declaration never reaches it.
        return None, "DTD and entity declarations are not supported."
    return tree, None


def _matching_scenario(processor, node, scenarios):
    """The single scenario whose match expression selects the document, or None.

    KoSIT requires a unique match and reports that no scenario applied otherwise.
    """
    matched = []
    for scenario in scenarios:
        xpath = processor.new_xpath_processor()
        for namespace in scenario.findall("s:namespace", NS):
            xpath.declare_namespace(namespace.get("prefix"), namespace.text.strip())
        xpath.set_context(xdm_item=node)
        if xpath.effective_boolean_value(scenario.findtext("s:match", namespaces=NS)):
            matched.append(scenario)
    return matched[0] if len(matched) == 1 else None


def _check_schema(tree, schema_file, results):
    """Record schema errors the way KoSIT does; return whether the document passed."""
    schema = etree.XMLSchema(etree.parse(str(schema_file)))
    if schema.validate(tree):
        return True
    for error in list(schema.error_log)[:MAX_SCHEMA_ERRORS]:
        entry = _element(results, IN, "xmlSyntaxError")
        _element(entry, IN, "message", error.message)
        _element(entry, IN, "severityCode", "SEVERITY_ERROR")
        _element(entry, IN, "rowNumber", str(error.line))
        _element(entry, IN, "columnNumber", str(error.column or -1))
    return False


def create_report(config, repository, source):
    """Validate ``source`` and return the VARL report as bytes."""
    from saxonche import PySaxonProcessor

    repository = Path(repository).resolve()
    data = Path(source).read_bytes()
    configuration = etree.parse(
        str(config), etree.XMLParser(resolve_entities=False, no_network=True)
    ).getroot()

    report_input = etree.Element(
        f"{{{IN}}}createReportInput", nsmap=NSMAP, frameworkVersion=FRAMEWORK_VERSION
    )
    _element(_element(report_input, IN, "engine"), IN, "name", engine_name())
    _element(
        report_input,
        IN,
        "timestamp",
        datetime.now().astimezone().isoformat(timespec="milliseconds"),
    )
    identification = _element(report_input, IN, "documentIdentification")
    document_hash = _element(identification, IN, "documentHash")
    _element(document_hash, IN, "hashAlgorithm", "SHA-256")
    _element(
        document_hash,
        IN,
        "hashValue",
        base64.b64encode(hashlib.sha256(data).digest()).decode("ascii"),
    )
    _element(identification, IN, "documentReference", Path(source).name)

    report_step = configuration.find("s:noScenarioReport", NS)
    with PySaxonProcessor(license=False) as processor:
        transformer = processor.new_xslt30_processor()
        tree, problem = _parse(data)
        if tree is None:
            wellformedness = _element(
                report_input, IN, "validationResultsWellformedness"
            )
            entry = _element(wellformedness, IN, "xmlSyntaxError")
            _element(entry, IN, "message", problem)
            _element(entry, IN, "severityCode", "SEVERITY_FATAL_ERROR")
            processing = _element(report_input, IN, "processingError")
            _element(processing, IN, "error", problem)
            # The report stylesheet requires the parameter; there is no document.
            node = processor.parse_xml(xml_text="<unreadable/>")
        else:
            node = processor.parse_xml(xml_text=etree.tostring(tree, encoding="unicode"))
            scenario = _matching_scenario(
                processor, node, configuration.findall("s:scenario", NS)
            )
            if scenario is not None:
                report_input.append(copy.deepcopy(scenario))
                report_step = scenario.find("s:createReport", NS)
            _element(report_input, IN, "validationResultsWellformedness")
            valid = scenario is not None
            for step in scenario.findall("s:validateWithXmlSchema", NS) if valid else ():
                results = _element(report_input, IN, "validationResultsXmlSchema")
                results.append(copy.deepcopy(step.find("s:resource", NS)))
                valid = _check_schema(tree, _resource(repository, step), results)
                if not valid:
                    break
            # As KoSIT does, the business rules run only on a schema-valid document.
            for step in scenario.findall("s:validateWithSchematron", NS) if valid else ():
                results = _element(report_input, IN, "validationResultsSchematron")
                results.append(copy.deepcopy(step.find("s:resource", NS)))
                rules = transformer.compile_stylesheet(
                    stylesheet_file=str(_resource(repository, step))
                )
                output = rules.transform_to_string(xdm_node=node)
                _element(results, IN, "results").append(
                    etree.fromstring(output.encode("utf-8"))
                )
        report = transformer.compile_stylesheet(
            stylesheet_file=str(_resource(repository, report_step))
        )
        report.set_parameter("input-document", node)
        return report.transform_to_string(
            xdm_node=processor.parse_xml(
                xml_text=etree.tostring(report_input, encoding="unicode")
            )
        ).encode("utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-s", "--scenarios", type=Path, required=True)
    parser.add_argument("-r", "--repository", type=Path, required=True)
    parser.add_argument("-o", "--output-directory", type=Path, required=True)
    parser.add_argument("source", type=Path)
    args = parser.parse_args(argv)
    try:
        report = create_report(args.scenarios, args.repository, args.source)
    except Exception as exc:  # noqa: BLE001  (any failure is "no verdict", never a crash dump)
        # No report is written, which the caller reads as an unavailable validator:
        # an engine problem must never be recorded as a verdict on the invoice.
        print(f"{type(exc).__name__}: {exc}"[:2000], file=sys.stderr)
        return 2
    # Named as KoSIT names it, so the caller reads either engine's report alike.
    target = args.output_directory / f"{args.source.stem}-report.xml"
    target.write_bytes(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
