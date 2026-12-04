"""Factur-X EN 16931 / PDF/A-3b generation and fail-closed conformance checks.

Every hybrid gets the structural checks in ``check_structure``. Whether veraPDF,
which needs Java, also judges PDF/A-3b conformance is the ``PDFA_CHECK`` setting.
"""

import hashlib
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured, ValidationError
from lxml import etree

from .bounded import ProcessingFailure, python_executable, run_bounded
from .kosit_runner import ValidatorUnavailable
from .verapdf import VERAPDF_SHA256, VERAPDF_VERSION  # noqa: F401  (re-exported)

# SHA-256 of weasyprint/sRGB2014.icc as shipped by WeasyPrint 70.x, which is the
# profile WeasyPrint embeds as the PDF/A output intent. Pinning it stops a PDF
# from claiming PDF/A-3b with an unexpected intent. Recompute and update this
# together with the WeasyPrint pin in pyproject.toml; a mismatch here reports
# "Incorrect output color profile" rather than a dependency problem.
ICC_SHA256 = "384b832de3412066743b52a75ee906b6fb9fb8d9e09e936fc2c43223815c6e0a"
FX_NAMESPACE = "urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#"
FX_PROPERTIES = {
    "DocumentType": "INVOICE",
    "DocumentFileName": "factur-x.xml",
    "Version": "1.0",
    "ConformanceLevel": "EN 16931",
}
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
EXT = "http://www.aiim.org/pdfa/ns/extension/"
SCHEMA = "http://www.aiim.org/pdfa/ns/schema#"
PROPERTY = "http://www.aiim.org/pdfa/ns/property#"
PDFA = "http://www.aiim.org/pdfa/ns/id/"
PDFA_CHECKS = ("auto", "structural", "verapdf")


def pdfa_check(settings):
    """``"structural"`` or ``"verapdf"``: what judges a hybrid's PDF/A conformance.

    ``auto`` runs veraPDF wherever ``VERAPDF_JAR`` is configured, so a setup that
    installed it keeps its independent check, and otherwise issues without Java on
    the structural checks alone. The evidence records which one applied.
    """
    choice = settings.get("PDFA_CHECK") or "auto"
    if choice not in PDFA_CHECKS:
        raise ImproperlyConfigured(
            "PDFA_CHECK must be one of: " + ", ".join(PDFA_CHECKS) + "."
        )
    if choice == "auto":
        choice = "verapdf" if settings.get("VERAPDF_JAR") else "structural"
    return choice


def metadata():
    """Standard Factur-X XMP properties and their PDF/A extension declaration."""
    root = etree.Element(
        etree.QName(RDF, "RDF"),
        nsmap={
            "rdf": RDF,
            "fx": FX_NAMESPACE,
            "pdfaExtension": EXT,
            "pdfaSchema": SCHEMA,
            "pdfaProperty": PROPERTY,
        },
    )
    description = etree.SubElement(
        root, etree.QName(RDF, "Description"), {etree.QName(RDF, "about"): ""}
    )
    for key, value in FX_PROPERTIES.items():
        etree.SubElement(description, etree.QName(FX_NAMESPACE, key)).text = value
    description = etree.SubElement(
        root, etree.QName(RDF, "Description"), {etree.QName(RDF, "about"): ""}
    )
    bag = etree.SubElement(
        etree.SubElement(description, etree.QName(EXT, "schemas")),
        etree.QName(RDF, "Bag"),
    )
    schema = etree.SubElement(
        bag, etree.QName(RDF, "li"), {etree.QName(RDF, "parseType"): "Resource"}
    )
    for key, value in {
        "schema": "Factur-X PDF/A Extension Schema",
        "namespaceURI": FX_NAMESPACE,
        "prefix": "fx",
    }.items():
        etree.SubElement(schema, etree.QName(SCHEMA, key)).text = value
    properties = etree.SubElement(
        etree.SubElement(schema, etree.QName(SCHEMA, "property")),
        etree.QName(RDF, "Seq"),
    )
    for name in FX_PROPERTIES:
        item = etree.SubElement(
            properties,
            etree.QName(RDF, "li"),
            {etree.QName(RDF, "parseType"): "Resource"},
        )
        for key, value in {
            "name": name,
            "valueType": "Text",
            "category": "external",
            "description": "Factur-X " + name,
        }.items():
            etree.SubElement(item, etree.QName(PROPERTY, key)).text = value
    return etree.tostring(root)


def check_structure(source, expected_xml, limits):
    """Private worker-only check; input/decompression/CPU/memory are bounded."""
    from pypdf import PdfReader

    from .cii import FACTURX_PROFILE
    from .inbound_pdf import extract_xml

    extracted = source.with_name("embedded.xml")
    extraction = extract_xml(source, extracted, limits)
    if "unsupported" in extraction or len(extraction["attachments"]) != 1:
        raise ValueError("Hybrid must contain exactly one XML attachment.")
    attachment = extraction["attachments"][0]
    if (
        attachment["name"] != "factur-x.xml"
        or attachment["relationship"] != "/Alternative"
    ):
        raise ValueError("Incorrect Factur-X attachment name or relationship.")
    data = extracted.read_bytes()
    if data != expected_xml.read_bytes():
        raise ValueError("Embedded XML differs from the validated invoice.")
    reader = PdfReader(source, strict=True)
    catalog = reader.trailer["/Root"]
    associated = catalog.get("/AF", [])
    if not associated or any(
        item.get_object().get("/UF") != "factur-x.xml"
        or item.get_object().get("/AFRelationship") != "/Alternative"
        for item in associated
    ):
        raise ValueError("Missing or inconsistent catalog associated file.")
    for item in associated:
        stream = item.get_object()["/EF"]["/F"]
        if stream.get_data() != data or str(stream.get("/Subtype")) not in {
            "/application/xml",
            "/text/xml",
        }:
            raise ValueError("Associated file data or MIME type is inconsistent.")
    xmp = catalog["/Metadata"].get_data()
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(xmp, parser)
    if root.getroottree().docinfo.doctype:
        raise ValueError("DTD in hybrid metadata is unsupported.")
    for namespace, properties in [
        (FX_NAMESPACE, FX_PROPERTIES),
        (PDFA, {"part": "3", "conformance": "B"}),
    ]:
        for name, value in properties.items():
            tag = "{" + namespace + "}" + name
            found = [n.text for n in root.iter(tag)] + [
                n.attrib[tag] for n in root.iter() if tag in n.attrib
            ]
            if found != [value]:
                raise ValueError("Incorrect hybrid metadata: " + name)
    if [n.text for n in root.iter("{" + SCHEMA + "}namespaceURI")] != [FX_NAMESPACE]:
        raise ValueError("Missing Factur-X extension schema.")
    if {n.text for n in root.iter("{" + PROPERTY + "}name")} != set(FX_PROPERTIES):
        raise ValueError("Incomplete Factur-X extension properties.")
    intents = catalog.get("/OutputIntents", [])
    if len(intents) != 1 or intents[0].get_object().get("/S") != "/GTS_PDFA1":
        raise ValueError("Missing PDF/A output intent.")
    icc = intents[0].get_object()["/DestOutputProfile"].get_data()
    if hashlib.sha256(icc).hexdigest() != ICC_SHA256:
        raise ValueError(
            "Incorrect output color profile; expected the pinned WeasyPrint sRGB intent."
        )
    xml_root = etree.fromstring(
        data, etree.XMLParser(resolve_entities=False, no_network=True)
    )
    ns = {
        "rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
        "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
    }
    if (
        xml_root.tag != "{" + ns["rsm"] + "}CrossIndustryInvoice"
        or xml_root.findtext(
            "rsm:ExchangedDocumentContext/ram:GuidelineSpecifiedDocumentContextParameter/ram:ID",
            namespaces=ns,
        )
        != FACTURX_PROFILE
    ):
        raise ValueError(
            "Embedded invoice does not declare the selected Factur-X profile."
        )
    return {
        "attachment_sha256": hashlib.sha256(data).hexdigest(),
        "xmp_sha256": hashlib.sha256(xmp).hexdigest(),
        "icc_sha256": ICC_SHA256,
        "profile": "Factur-X 1.09 EN 16931",
        "pdfa": "3b",
        "relationship": "Alternative",
        "pages": len(reader.pages),
    }


def checker(settings):
    path = Path(settings.get("VERAPDF_JAR", ""))
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest() != VERAPDF_SHA256:
            raise OSError("Unexpected veraPDF distribution")
    except OSError as exc:
        raise ValidatorUnavailable(
            "Configure VERAPDF_JAR with the pinned veraPDF 1.30.2 CLI jar before hybrid finalization."
        ) from exc
    return path.resolve()


def preflight(settings):
    """The verified veraPDF jar, or ``None`` when the structural checks suffice."""
    return checker(settings) if pdfa_check(settings) == "verapdf" else None


@dataclass(frozen=True)
class HybridEvidence:
    # The veraPDF report; ``None`` when only the structural checks ran.
    report: str | None
    evidence: dict


def validate_hybrid(pdf, xml, settings, *, jar=None):
    """Check the generated hybrid. ``jar`` reuses an already verified checker path."""
    from .validation import validation_limits

    limits = validation_limits(settings)
    mode = pdfa_check(settings)
    if mode == "verapdf" and jar is None:
        jar = checker(settings)
    if len(pdf) > limits["expanded_bytes"]:
        raise ValidationError("Generated PDF exceeds the configured size limit.")
    with tempfile.TemporaryDirectory(prefix="xrechnung-hybrid-") as directory:
        work = Path(directory)
        source, expected = work / "invoice.pdf", work / "invoice.xml"
        source.write_bytes(pdf)
        expected.write_bytes(xml)
        task = work / "task.json"
        task.write_text(
            json.dumps(
                {
                    "mode": "hybrid",
                    "source": str(source),
                    "expected": str(expected),
                    "limits": limits,
                }
            )
        )
        try:
            code, output, _ = run_bounded(
                [
                    python_executable(),
                    "-m",
                    "django_xrechnung.inbound_worker",
                    str(task),
                ],
                seconds=limits["seconds"],
                output_bytes=limits["output_bytes"],
            )
            if code:
                raise ProcessingFailure(
                    "Hybrid inspection exceeded its resource limits."
                )
            inspected = json.loads(output)
            if "unavailable" in inspected:
                raise ValidatorUnavailable(inspected["unavailable"])
            if "error" in inspected:
                raise ValidationError(inspected["error"])
            if mode == "structural":
                # WeasyPrint wrote the file as PDF/A-3b and check_structure confirmed
                # the Factur-X parts of it; nothing independent judged the rest.
                return HybridEvidence(None, {**inspected, "pdfa_check": mode})
            command = [
                str(settings.get("JAVA_BIN", "java")),
                "-Xmx512m",
                # Same one-shot JVM as the validator; see kosit_command().
                "-XX:TieredStopAtLevel=1",
                "-Duser.home=" + str(work),
                "-cp",
                str(jar),
                "org.verapdf.apps.GreenfieldCliWrapper",
                "--format",
                "xml",
                "--flavour",
                "3b",
                str(source),
            ]
            code, report, _ = run_bounded(
                command, seconds=limits["seconds"], output_bytes=limits["report_bytes"]
            )
            root = etree.fromstring(
                report, etree.XMLParser(resolve_entities=False, no_network=True)
            )
            validations = root.findall(".//validationReport")
            batch = root.find("batchSummary")
            summary = root.find("batchSummary/validationReports")
            releases = {
                n.get("id"): n.get("version")
                for n in root.findall("buildInformation/releaseDetails")
            }
            if (
                code
                or len(validations) != 1
                or validations[0].get("isCompliant") != "true"
                or validations[0].get("jobEndStatus") != "normal"
                or validations[0].get("profileName") != "PDF/A-3b validation profile"
                or batch is None
                or batch.get("totalJobs") != "1"
                or any(
                    batch.get(key) != "0"
                    for key in (
                        "failedToParse",
                        "encrypted",
                        "outOfMemory",
                        "veraExceptions",
                    )
                )
                or summary is None
                or summary.get("compliant") != "1"
                or summary.get("nonCompliant") != "0"
                or summary.get("failedJobs") != "0"
                or releases.get("core") != VERAPDF_VERSION
            ):
                raise ValidationError(
                    "veraPDF rejected the generated PDF/A-3b invoice."
                )
        except (ProcessingFailure, OSError, ValueError, etree.XMLSyntaxError) as exc:
            raise ValidatorUnavailable(
                "Hybrid conformance checking could not complete: " + str(exc)[:500]
            ) from exc
        # The XML in the finished PDF is not validated a second time: check_structure
        # compared it byte for byte with the document the validator already accepted,
        # and the validator is deterministic. finalize_invoice() confirms the same
        # thing independently, by comparing attachment_sha256 with the issued
        # xml_sha256 it computes itself.
        return HybridEvidence(
            report.decode("utf-8"),
            {
                **inspected,
                "pdfa_check": mode,
                "verapdf": VERAPDF_VERSION,
                "verapdf_sha256": VERAPDF_SHA256,
            },
        )
