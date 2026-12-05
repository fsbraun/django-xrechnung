import io
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from lxml import etree
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from django_xrechnung.cii import render_cii
from django_xrechnung.hybrid import (
    FX_NAMESPACE,
    check_structure,
    checker,
    pdfa_check,
    preflight,
    validate_hybrid,
)
from django_xrechnung.inbound import DEFAULT_LIMITS
from django_xrechnung.inbound_processing import ProcessingFailure
from django_xrechnung.pdf import render_pdf
from django_xrechnung.services import calculate_totals
from django_xrechnung.snapshot import freeze_invoice
from django_xrechnung.validation import ValidatorUnavailable

pytestmark = pytest.mark.django_db


@pytest.fixture
def generated(invoice):
    invoice.xml_syntax, invoice.xml_profile, invoice.pdf_mode = (
        "cii",
        "facturx_en16931",
        "facturx",
    )
    lines = list(invoice.line_items.all())
    snapshot = freeze_invoice(invoice, lines, calculate_totals(lines))
    xml = render_cii(snapshot)
    return render_pdf(snapshot, xml=xml), xml


def rewrite(pdf, mutate):
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf)))
    mutate(writer)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def change_xmp(writer, mutate):
    root = etree.fromstring(writer._root_object["/Metadata"].get_data())
    mutate(root)
    stream = DecodedStreamObject()
    stream.set_data(etree.tostring(root))
    stream[NameObject("/Type")] = NameObject("/Metadata")
    stream[NameObject("/Subtype")] = NameObject("/XML")
    writer._root_object[NameObject("/Metadata")] = writer._add_object(stream)


@pytest.mark.parametrize(
    "mutation,match",
    [
        ("relationship", "relationship"),
        ("associated", "associated"),
        ("mime", "MIME"),
        ("filename", "associated"),
        ("extra", "exactly one"),
        ("metadata", "metadata"),
        ("duplicate", "metadata"),
        ("schema", "schema"),
        ("properties", "properties"),
        ("intent", "intent"),
        ("icc", "color"),
        ("bytes", "differs"),
        ("doctype", "DTD"),
    ],
)
def test_corrupted_hybrid_structure_fails(generated, tmp_path, mutation, match):
    pdf, xml = generated

    def corrupt(writer):
        catalog = writer._root_object
        if mutation == "relationship":
            catalog["/AF"][0].get_object()[NameObject("/AFRelationship")] = NameObject(
                "/Data"
            )
        elif mutation == "associated":
            del catalog["/AF"]
        elif mutation == "mime":
            catalog["/AF"][0].get_object()["/EF"]["/F"][NameObject("/Subtype")] = (
                NameObject("/application/octet-stream")
            )
        elif mutation == "filename":
            from pypdf.generic import TextStringObject

            file = catalog["/AF"][0].get_object()
            file[NameObject("/UF")] = file[NameObject("/F")] = TextStringObject(
                "wrong.xml"
            )
        elif mutation == "extra":
            writer.add_attachment("extra.txt", b"other data")
        elif mutation == "metadata":
            change_xmp(
                writer,
                lambda root: setattr(
                    next(root.iter("{" + FX_NAMESPACE + "}ConformanceLevel")),
                    "text",
                    "BASIC",
                ),
            )
        elif mutation == "duplicate":
            import copy

            def duplicate(root):
                node = next(root.iter("{" + FX_NAMESPACE + "}Version"))
                node.getparent().append(copy.deepcopy(node))

            change_xmp(writer, duplicate)
        elif mutation == "schema":
            change_xmp(
                writer,
                lambda root: setattr(
                    next(
                        root.iter("{http://www.aiim.org/pdfa/ns/schema#}namespaceURI")
                    ),
                    "text",
                    "other",
                ),
            )
        elif mutation == "properties":

            def remove(root):
                node = next(root.iter("{http://www.aiim.org/pdfa/ns/property#}name"))
                node.getparent().remove(node)

            change_xmp(writer, remove)
        elif mutation == "intent":
            del catalog["/OutputIntents"]
        elif mutation == "icc":
            catalog["/OutputIntents"][0].get_object()["/DestOutputProfile"].set_data(
                b"wrong"
            )
        elif mutation == "doctype":
            original = catalog["/Metadata"].get_data()
            stream = DecodedStreamObject()
            stream.set_data(b"<!DOCTYPE x []>" + original)
            catalog[NameObject("/Metadata")] = writer._add_object(stream)

    if mutation != "bytes":
        pdf = rewrite(pdf, corrupt)
    else:
        xml = xml.replace(b"InvoiceCurrencyCode>EUR", b"InvoiceCurrencyCode>USD")
    source, expected = tmp_path / "invoice.pdf", tmp_path / "invoice.xml"
    source.write_bytes(pdf)
    expected.write_bytes(xml)
    with pytest.raises(ValueError, match=match):
        check_structure(source, expected, DEFAULT_LIMITS)


def test_valid_structure_and_wrong_xml_profile(generated, tmp_path):
    pdf, xml = generated
    source, expected = tmp_path / "invoice.pdf", tmp_path / "invoice.xml"
    source.write_bytes(pdf)
    expected.write_bytes(xml)
    result = check_structure(source, expected, DEFAULT_LIMITS)
    assert result["profile"] == "Factur-X 1.09 EN 16931"
    from weasyprint import HTML, Attachment

    from django_xrechnung.hybrid import metadata

    wrong = xml.replace(b"urn:cen.eu:en16931:2017", b"urn:other-profile")
    document = HTML(string="<p>Invoice</p>").render()
    document.metadata.attachments = [
        Attachment(string=wrong, name="factur-x.xml", relationship="Alternative")
    ]
    document.metadata.xmp_metadata = [metadata()]
    source.write_bytes(document.write_pdf(pdf_variant="pdf/a-3b"))
    expected.write_bytes(wrong)
    with pytest.raises(ValueError, match="profile"):
        check_structure(source, expected, DEFAULT_LIMITS)


def test_checker_missing_or_changed(tmp_path):
    with pytest.raises(ValidatorUnavailable):
        checker({})
    jar = tmp_path / "cli.jar"
    jar.write_bytes(b"changed")
    with pytest.raises(ValidatorUnavailable):
        checker({"VERAPDF_JAR": str(jar)})


@pytest.mark.parametrize(
    "result",
    [
        (1, b"", b""),
        (0, b"not JSON", b""),
        (0, b'{"error":"missing embedding"}', b""),
        (0, b'{"unavailable":"missing dependency"}', b""),
    ],
)
def test_worker_failure_is_not_acceptance(generated, monkeypatch, result):
    monkeypatch.setattr(
        "django_xrechnung.hybrid.checker", lambda settings: Path("/unused")
    )
    monkeypatch.setattr("django_xrechnung.hybrid.run_bounded", lambda *a, **k: result)
    with pytest.raises((ValidationError, ValidatorUnavailable)):
        validate_hybrid(*generated, {})


def test_resource_failure_and_size_limit(generated, monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.hybrid.checker", lambda settings: Path("/unused")
    )

    def fail(*args, **kwargs):
        raise ProcessingFailure("timeout")

    monkeypatch.setattr("django_xrechnung.hybrid.run_bounded", fail)
    with pytest.raises(ValidatorUnavailable, match="timeout"):
        validate_hybrid(*generated, {})
    with pytest.raises(ValidationError, match="size limit"):
        validate_hybrid(*generated, {"VALIDATION_LIMITS": {"expanded_bytes": 1}})


@pytest.mark.hybrid
@pytest.mark.kosit
def test_independent_verapdf_rejects_missing_font_program(generated, settings):
    def remove_fonts(writer):
        for page in writer.pages:
            for font in page["/Resources"]["/Font"].values():
                for child in font.get_object().get("/DescendantFonts", []):
                    descriptor = child.get_object()["/FontDescriptor"]
                    for key in ["/FontFile", "/FontFile2", "/FontFile3"]:
                        if key in descriptor:
                            del descriptor[key]

    pdf = rewrite(generated[0], remove_fonts)
    with pytest.raises(ValidationError, match="veraPDF rejected"):
        validate_hybrid(pdf, generated[1], settings.DJANGO_XRECHNUNG)


@pytest.mark.parametrize(
    "mutation",
    ["exit", "malformed", "rejected", "missing", "wrong-version", "wrong-profile"],
)
def test_verapdf_report_must_prove_complete_acceptance(
    generated, monkeypatch, mutation
):

    report = b"""<report><buildInformation><releaseDetails id="core" version="1.30.2"/></buildInformation>
    <jobs><job><validationReport isCompliant="true" jobEndStatus="normal" profileName="PDF/A-3b validation profile"/></job></jobs>
    <batchSummary totalJobs="1" failedToParse="0" encrypted="0" outOfMemory="0" veraExceptions="0"><validationReports compliant="1" nonCompliant="0" failedJobs="0"/></batchSummary></report>"""
    if mutation == "malformed":
        report = b"invalid"
    if mutation == "rejected":
        report = report.replace(b'isCompliant="true"', b'isCompliant="false"')
    if mutation == "missing":
        report = report.replace(b"batchSummary", b"other")
    if mutation == "wrong-version":
        report = report.replace(b"1.30.2", b"1.0.0")
    if mutation == "wrong-profile":
        report = report.replace(b"PDF/A-3b", b"PDF/A-1b")
    results = iter([(0, b"{}", b""), (1 if mutation == "exit" else 0, report, b"")])
    monkeypatch.setattr(
        "django_xrechnung.hybrid.checker", lambda config: Path("/unused")
    )
    monkeypatch.setattr(
        "django_xrechnung.hybrid.run_bounded", lambda *a, **k: next(results)
    )
    with pytest.raises((ValidationError, ValidatorUnavailable)):
        validate_hybrid(*generated, {"PDFA_CHECK": "verapdf"})


def test_pdfa_check_keeps_verapdf_where_it_is_installed(tmp_path):
    assert pdfa_check({}) == pdfa_check({"PDFA_CHECK": "auto"}) == "structural"
    assert pdfa_check({"VERAPDF_JAR": "/some/cli.jar"}) == "verapdf"
    # An explicit choice wins over what happens to be installed.
    assert (
        pdfa_check({"PDFA_CHECK": "structural", "VERAPDF_JAR": "/some/cli.jar"})
        == "structural"
    )
    with pytest.raises(ImproperlyConfigured, match="PDFA_CHECK"):
        pdfa_check({"PDFA_CHECK": "strict"})
    assert preflight({}) is None
    # Asking for veraPDF without it is refused rather than quietly downgraded.
    with pytest.raises(ValidatorUnavailable, match="VERAPDF_JAR"):
        preflight({"PDFA_CHECK": "verapdf"})
    with pytest.raises(ValidatorUnavailable, match="VERAPDF_JAR"):
        validate_hybrid(b"%PDF", b"<xml/>", {"PDFA_CHECK": "verapdf"})


def test_structural_check_needs_no_java(generated):
    """The default: the real worker inspects the file, and no JVM is started."""
    pdf, xml = generated
    result = validate_hybrid(pdf, xml, {"JAVA_BIN": "/nonexistent/java"})
    assert result.report is None
    assert result.evidence["pdfa_check"] == "structural"
    assert result.evidence["pdfa"] == "3b"
    assert "verapdf" not in result.evidence
    # The structural checks still bite without veraPDF behind them.
    with pytest.raises(ValidationError, match="differs"):
        validate_hybrid(pdf, xml + b" ", {})


@pytest.mark.hybrid
@pytest.mark.parametrize("locale", ["de", "en"])
@pytest.mark.parametrize("pages", ["one", "many"])
def test_what_the_structural_check_issues_passes_verapdf(
    invoice, settings, locale, pages
):
    """Without veraPDF at issuance, CI is what proves the PDF/A-3b claim.

    This renders what an installation without Java issues, from the bundled
    template, and puts exactly those bytes through the pinned veraPDF.
    """
    from django_xrechnung.models import XRechnungLineItem

    invoice.xml_syntax, invoice.xml_profile, invoice.pdf_mode = (
        "cii",
        "facturx_en16931",
        "facturx",
    )
    invoice.document_locale = locale
    if pages == "many":
        for position in range(2, 40):
            XRechnungLineItem.objects.create(
                invoice=invoice,
                position=position,
                description="Überprüfung für Müller & Söhne: Straße, Größe, Maß. " * 6,
                quantity=1,
                unit_price=10,
                tax_rate=7 if position % 2 else 19,
            )
    invoice.save()
    lines = list(invoice.line_items.all())
    snapshot = freeze_invoice(invoice, lines, calculate_totals(lines))
    xml = render_cii(snapshot)
    pdf = render_pdf(snapshot, xml=xml)
    configured = settings.DJANGO_XRECHNUNG
    issued = validate_hybrid(pdf, xml, {**configured, "PDFA_CHECK": "structural"})
    assert issued.report is None and issued.evidence["pdfa_check"] == "structural"
    assert (issued.evidence["pages"] > 1) == (pages == "many")
    checked = validate_hybrid(pdf, xml, {**configured, "PDFA_CHECK": "verapdf"})
    assert checked.evidence["verapdf"] == "1.30.2"
    assert 'isCompliant="true"' in checked.report


def test_the_worker_imports_without_any_django_settings():
    """The hybrid check runs in a worker process that may have no settings at all:
    a host that calls settings.configure() passes nothing to it. Nothing on the
    worker's import path may translate, or read a setting, at import time."""
    import os
    import subprocess  # nosec B404
    import sys

    environment = {
        key: value for key, value in os.environ.items() if key != "DJANGO_SETTINGS_MODULE"
    }
    completed = subprocess.run(  # nosec B603
        [
            sys.executable,
            "-c",
            "import django_xrechnung.inbound_worker, django_xrechnung.cii, "
            "django_xrechnung.inbound_pdf",
        ],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
