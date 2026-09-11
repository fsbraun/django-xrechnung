import hashlib
import io
import json
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject

from django_xrechnung.inbound import (
    DEFAULT_LIMITS,
    create_inbox,
    ingest_document,
    retry_document,
)
from django_xrechnung.inbound_pdf import extract_xml
from django_xrechnung.inbound_processing import run_bounded
from django_xrechnung.inbound_profiles import (
    FACTURX_PROFILES,
    route,
    scenario_repository,
)
from django_xrechnung.inbound_worker import inspect_xml
from django_xrechnung.validation import ValidatorUnavailable

CORPUS = Path(__file__).parent / "fixtures" / "inbound"
CASES = json.loads((CORPUS / "manifest.json").read_text())["cases"]
pytestmark = pytest.mark.django_db(transaction=True)


def pdf(*attachments, encrypted=False, associated=False, compressed=False):
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    for name, content in attachments:
        attachment = writer.add_attachment(name, content)
        if associated:
            writer.root_object[NameObject("/AF")] = ArrayObject(
                [attachment.pdf_object.indirect_reference]
            )
            del writer.root_object["/Names"]
        if compressed:
            entry = attachment.pdf_object["/EF"]
            entry[NameObject("/F")] = writer._add_object(entry["/F"].flate_encode())
    if encrypted:
        writer.encrypt("password")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def receive(data, user, **kwargs):
    inbox = create_inbox(user=user, name="Formats")
    doc, created = ingest_document(inbox.pk, data, user=user, **kwargs)
    assert created and bytes(doc.original) == data
    return doc


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["file"])
def test_corpus_checksums_and_cii_reader(case):
    data = (CORPUS / case["file"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == case["sha256"]
    assert case["origin"] and case["license"]
    if case["file"] in {
        "minimum.xml",
        "basicwl.xml",
        "basic.xml",
        "en16931.xml",
        "extended.xml",
        "xrechnung-cii-valid.xml",
    }:
        from drafthorse.models.document import Document

        parsed = Document.parse(data, strict=False)
        assert str(parsed.header.id)
        assert str(parsed.context.guideline_parameter.id) == case["profile"]


@pytest.mark.kosit
@pytest.mark.parametrize("case", CASES, ids=lambda case: case["file"])
def test_corpus_receipts(case, accountant):
    data = (CORPUS / case["file"]).read_bytes()
    doc = receive(data, accountant, filename="misleading.txt", media_type="text/plain")
    attempt = doc.latest_attempt
    assert attempt.validation_state == case["expected_state"], attempt.findings
    if case["profile"]:
        assert attempt.profile == case["profile"]
    if case["expected_state"] == "accepted":
        assert attempt.report and b"assessment" in attempt.report
        assert (
            attempt.report_sha256 == hashlib.sha256(bytes(attempt.report)).hexdigest()
        )
    if case["file"] == "rejected-cii.xml":
        assert b"BR-CO-16" in attempt.report
    if case["file"] in {"hybrid.pdf", "misnamed.pdf"}:
        assert bytes(attempt.extracted_xml) == (CORPUS / "en16931.xml").read_bytes()
        assert (
            attempt.extracted_xml_sha256
            == hashlib.sha256(bytes(attempt.extracted_xml)).hexdigest()
        )
        assert (
            attempt.evidence["attachments"][0]["sha256"] == attempt.extracted_xml_sha256
        )
        assert attempt.detected_media_type == "application/pdf"
    if case["file"] == "multiple.pdf":
        assert not attempt.extracted_xml and len(attempt.evidence["attachments"]) == 2
    if case["file"] in {
        "ubl.xml",
        "ubl-credit.xml",
        "basic.xml",
        "en16931.xml",
        "xrechnung-cii.xml",
        "xrechnung-cii-valid.xml",
        "hybrid.pdf",
        "misnamed.pdf",
    }:
        assert attempt.parsing_state == attempt.reconciliation_state == "accepted"
    elif case["file"] == "rejected-cii.xml":
        assert attempt.parsing_state == "accepted"
        assert attempt.reconciliation_state == "rejected"
    elif case["file"] in {
        "minimum.xml",
        "basicwl.xml",
        "extended.xml",
        "unsupported-profile.xml",
    }:
        assert attempt.parsing_state == "accepted"
        assert attempt.reconciliation_state in {"accepted", "unsupported"}
    else:
        assert attempt.parsing_state == attempt.reconciliation_state == "not_run"


@pytest.mark.parametrize("associated", [False, True])
def test_extraction_retry_retains_original_and_earlier_evidence(accountant, associated):
    xml = (CORPUS / "unsupported-profile.xml").read_bytes()
    data = pdf(("../../unsafe.xml", xml), associated=associated)
    doc = receive(data, accountant)
    first = doc.latest_attempt
    assert bytes(first.extracted_xml) == xml
    assert first.evidence["attachments"][0]["name"] == "../../unsafe.xml"
    second = retry_document(doc.pk, user=accountant)
    first.refresh_from_db()
    assert first.pk != second.pk
    assert bytes(first.extracted_xml) == bytes(second.extracted_xml) == xml
    assert bytes(doc.original) == data
    first.extracted_xml = b"changed"
    with pytest.raises(ValidationError):
        first.save()


def test_duplicate_names_are_ambiguous(accountant):
    data = pdf(("invoice.xml", b"<one/>"), ("invoice.xml", b"<two/>"))
    attempt = receive(data, accountant).latest_attempt
    assert attempt.validation_state == "unsupported"
    assert "Multiple" in attempt.findings[0]
    assert not attempt.extracted_xml
    assert len(attempt.evidence["attachments"]) == 2


def test_encrypted_pdf_retained(accountant):
    attempt = receive(pdf(encrypted=True), accountant).latest_attempt
    assert attempt.validation_state == "unsupported"
    assert "Encrypted" in attempt.findings[0]


@pytest.mark.parametrize(
    "limits,data",
    [
        ({"attachments": 1}, pdf(("one.xml", b"<one/>"), ("two.xml", b"<two/>"))),
        (
            {"expanded_bytes": 1000},
            pdf(("big.xml", b"<x>" + b"x" * 100000 + b"</x>"), compressed=True),
        ),
        (
            {"expanded_bytes": 1000},
            pdf(("one.bin", b"x" * 600), ("two.bin", b"x" * 600)),
        ),
    ],
)
def test_pdf_limits_keep_receipt(accountant, settings, limits, data):
    settings.DJANGO_XRECHNUNG = {"INBOUND_LIMITS": limits}
    attempt = receive(data, accountant).latest_attempt
    assert attempt.validation_state == "rejected", attempt.findings
    assert attempt.findings and not attempt.report


def test_malformed_attachment_xml_is_preserved(accountant):
    attempt = receive(pdf(("factur-x.xml", b"<broken>")), accountant).latest_attempt
    assert attempt.validation_state == "rejected"
    assert bytes(attempt.extracted_xml) == b"<broken>"
    assert attempt.evidence["selected_attachment"] == 0


def test_missing_pdf_dependency_leaves_unavailable_attempt(accountant, monkeypatch):
    def without_site(command, **kwargs):
        return run_bounded([command[0], "-S", *command[1:]], **kwargs)

    monkeypatch.setattr("django_xrechnung.inbound_processing.run_bounded", without_site)
    attempt = receive(pdf(), accountant).latest_attempt
    assert attempt.validation_state == "unavailable"
    assert "[inbound]" in attempt.findings[0]


def test_profile_detection_uses_exact_path(tmp_path):
    source = tmp_path / "invoice.xml"
    cii = (CORPUS / "en16931.xml").read_bytes()
    # The business process ID and other nested IDs must not become the profile.
    result = inspect_xml(CORPUS / "xrechnung-cii-valid.xml", DEFAULT_LIMITS)
    assert result["profile"].endswith("xrechnung_3.0")
    source.write_bytes(
        cii.replace(b"GuidelineSpecifiedDocumentContextParameter", b"OtherParameter")
    )
    assert inspect_xml(source, DEFAULT_LIMITS)["profile"] == ""
    assert route("unknown_xml", "urn:cen.eu:en16931:2017") is None
    assert route("ubl_invoice", "urn:cen.eu:en16931:2017") is None


@pytest.mark.parametrize("value", ["wrong-version", "modified-rules"])
def test_facturx_dependency_must_match_pin(tmp_path, monkeypatch, value):
    monkeypatch.setattr(
        "django_xrechnung.inbound_profiles.version",
        lambda name: "wrong" if value == "wrong-version" else "6.8",
    )
    if value == "modified-rules":
        monkeypatch.setattr(
            "django_xrechnung.inbound_profiles.digest", lambda path: "changed"
        )
    with pytest.raises(ValidatorUnavailable, match="pinned"):
        scenario_repository(tmp_path, FACTURX_PROFILES[next(iter(FACTURX_PROFILES))])


def test_facturx_missing_dependency(monkeypatch, tmp_path):
    from importlib.metadata import PackageNotFoundError

    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr("django_xrechnung.inbound_profiles.version", missing)
    with pytest.raises(ValidatorUnavailable):
        scenario_repository(tmp_path, FACTURX_PROFILES[next(iter(FACTURX_PROFILES))])
    # The XRechnung route needs no Factur-X rules: it uses the installation itself.
    scenarios = scenario_repository(tmp_path, "xrechnung")
    assert (scenarios.config, scenarios.repository) == (
        tmp_path / "scenarios.xml",
        tmp_path,
    )


def test_pdf_attachment_tree_cycle(accountant):
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    tree = DictionaryObject()
    ref = writer._add_object(tree)
    tree[NameObject("/Kids")] = ArrayObject([ref])
    writer.root_object[NameObject("/Names")] = DictionaryObject(
        {NameObject("/EmbeddedFiles"): ref}
    )
    out = io.BytesIO()
    writer.write(out)
    attempt = receive(out.getvalue(), accountant).latest_attempt
    assert attempt.validation_state == "rejected"
    assert "Cyclic" in attempt.findings[0]


def test_pdf_name_and_af_reference_same_attachment(accountant):
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    attachment = writer.add_attachment("invoice.xml", b"<unknown/>")
    writer.root_object[NameObject("/AF")] = ArrayObject(
        [attachment.pdf_object.indirect_reference]
    )
    out = io.BytesIO()
    writer.write(out)
    attempt = receive(out.getvalue(), accountant).latest_attempt
    assert len(attempt.evidence["attachments"]) == 1
    assert bytes(attempt.extracted_xml) == b"<unknown/>"


@pytest.mark.parametrize("kind", ["long-name", "odd-tree", "compression"])
def test_malformed_pdf_attachment_metadata(accountant, kind):
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    attachment = writer.add_attachment(
        "x" * 501 if kind == "long-name" else "invoice.xml", b"<unknown/>"
    )
    if kind == "odd-tree":
        writer.root_object["/Names"]["/EmbeddedFiles"]["/Names"].pop()
    if kind == "compression":
        attachment._embedded_file[NameObject("/Filter")] = NameObject("/DCTDecode")
    out = io.BytesIO()
    writer.write(out)
    attempt = receive(out.getvalue(), accountant).latest_attempt
    assert attempt.validation_state == "rejected"
    assert not attempt.extracted_xml


def test_pdf_only_non_xml_attachments(accountant):
    attempt = receive(pdf(("readme.txt", b"Hello")), accountant).latest_attempt
    assert attempt.validation_state == "unsupported"
    assert attempt.evidence["attachments"][0]["xml_candidate"] is False


def test_pdf_dependency_version_mismatch(monkeypatch, tmp_path):
    monkeypatch.setattr("django_xrechnung.inbound_pdf.version", lambda name: "wrong")
    with pytest.raises(ImportError, match="pinned"):
        extract_xml(CORPUS / "hybrid.pdf", tmp_path / "invoice.xml", DEFAULT_LIMITS)


@pytest.mark.parametrize(
    "xml,fragment",
    [
        (
            b'<r xmlns:c="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"><c:CustomizationID>a</c:CustomizationID><c:CustomizationID>b</c:CustomizationID></r>',
            "Multiple profile",
        ),
        (
            b'<r xmlns:c="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"><c:CustomizationID>'
            + b"x" * 501
            + b"</c:CustomizationID></r>",
            "too long",
        ),
        (
            b"<r><EmbeddedDocumentBinaryObject>"
            + b"A" * 1000
            + b"</EmbeddedDocumentBinaryObject></r>",
            "Embedded data",
        ),
    ],
)
def test_xml_inspection_limits(tmp_path, xml, fragment):
    source = tmp_path / "invoice.xml"
    source.write_bytes(xml)
    limits = {**DEFAULT_LIMITS, "expanded_bytes": len(xml) + 1}
    with pytest.raises(ValueError, match=fragment):
        inspect_xml(source, limits)
