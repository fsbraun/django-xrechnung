"""Supporting documents: BG-24, BT-122 to BT-125 (F-3.8, plan 8B.2)."""

from base64 import b64decode

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from lxml import etree

from django_xrechnung.models import MAX_ATTACHMENT_BYTES, XRechnungAttachment
from django_xrechnung.services import finalize_invoice, validate_invoice
from django_xrechnung.ubl import NS

pytestmark = pytest.mark.django_db

RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
PDF_BYTES = b"%PDF-1.4 a small but real-looking attachment"


def lines_of(invoice):
    return list(invoice.line_items.prefetch_related("allowance_charges").all())


def ubl_of(invoice):
    from django_xrechnung.ubl import render_ubl

    lines = lines_of(invoice)
    return etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))


def attach(invoice, **overrides):
    values = {
        "invoice": invoice,
        "reference": "ANL-1",
        "description": "Stundennachweis",
    }
    values.update(overrides)
    return XRechnungAttachment.objects.create(**values)


def embedded(name="nachweis.pdf", content=PDF_BYTES, mime="application/pdf"):
    return {
        "file": SimpleUploadedFile(name, content, content_type=mime),
        "mime_type": mime,
        "filename": name,
    }


# --- embedding -------------------------------------------------------------


def test_an_embedded_document_travels_as_base64(invoice):
    attach(invoice, **embedded())
    invoice.refresh_from_db()
    node = ubl_of(invoice).find("cac:AdditionalDocumentReference", NS)
    assert node.find("cbc:ID", NS).text == "ANL-1"
    assert node.find("cbc:DocumentDescription", NS).text == "Stundennachweis"
    binary = node.find("cac:Attachment/cbc:EmbeddedDocumentBinaryObject", NS)
    assert b64decode(binary.text) == PDF_BYTES
    assert binary.get("mimeCode") == "application/pdf"
    assert binary.get("filename") == "nachweis.pdf"


def test_an_external_location_is_written_but_never_fetched(invoice, monkeypatch):
    """Retrieving a URL from invoice data would make issuance depend on a stranger."""
    import urllib.request

    def explode(*args, **kwargs):
        raise AssertionError("issuance must not open external URLs")

    monkeypatch.setattr(urllib.request, "urlopen", explode)
    attach(invoice, external_uri="https://example.org/nachweis.pdf")
    invoice.refresh_from_db()
    node = ubl_of(invoice).find("cac:AdditionalDocumentReference", NS)
    uri = node.find("cac:Attachment/cac:ExternalReference/cbc:URI", NS)
    assert uri.text == "https://example.org/nachweis.pdf"
    assert node.find("cac:Attachment/cbc:EmbeddedDocumentBinaryObject", NS) is None


def test_a_bare_reference_needs_no_document_at_all(invoice):
    attach(invoice)
    invoice.refresh_from_db()
    node = ubl_of(invoice).find("cac:AdditionalDocumentReference", NS)
    assert node.find("cbc:ID", NS).text == "ANL-1"
    assert node.find("cac:Attachment", NS) is None


def test_several_attachments_each_get_their_own_reference(invoice):
    attach(invoice, reference="ANL-1")
    attach(invoice, reference="ANL-2", description="Zweiter Nachweis")
    invoice.refresh_from_db()
    ids = [
        n.find("cbc:ID", NS).text
        for n in ubl_of(invoice).findall("cac:AdditionalDocumentReference", NS)
    ]
    assert ids == ["ANL-1", "ANL-2"]


def test_attachments_sit_before_the_project_reference(invoice):
    """UBL puts cac:AdditionalDocumentReference ahead of cac:ProjectReference."""
    invoice.project_reference = "PRJ-17"
    invoice.contract_reference = "V-1"
    invoice.save()
    attach(invoice)
    invoice.refresh_from_db()
    names = [etree.QName(child).localname for child in ubl_of(invoice)]
    assert names.index("ContractDocumentReference") < names.index(
        "AdditionalDocumentReference"
    )
    assert names.index("AdditionalDocumentReference") < names.index("ProjectReference")


# --- limits ----------------------------------------------------------------


def test_an_unsupported_media_type_is_refused(invoice):
    with pytest.raises(ValidationError) as exc:
        attach(invoice, **embedded("script.exe", b"MZ", "application/x-msdownload"))
    assert "mime_type" in exc.value.message_dict


def test_an_oversized_attachment_is_refused(invoice):
    big = b"%PDF-1.4" + b"0" * MAX_ATTACHMENT_BYTES
    with pytest.raises(ValidationError) as exc:
        attach(invoice, **embedded("gross.pdf", big))
    assert "file" in exc.value.message_dict


def test_an_embedded_document_needs_a_name_and_a_type(invoice):
    with pytest.raises(ValidationError) as exc:
        XRechnungAttachment.objects.create(
            invoice=invoice,
            reference="ANL-1",
            file=SimpleUploadedFile("x.pdf", PDF_BYTES),
            mime_type="",
            filename="",
        )
    assert {"mime_type", "filename"} <= set(exc.value.message_dict)


def test_a_reference_is_always_required(invoice):
    with pytest.raises(ValidationError):
        attach(invoice, reference="")


def test_finalized_invoices_refuse_attachment_changes(invoice, monkeypatch):
    from tests.validation_helpers import accepted_validation

    row = attach(invoice)
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    with pytest.raises(ValidationError):
        attach(invoice, reference="ANL-2")
    with pytest.raises(ValidationError):
        row.delete()


# --- CII and the official validator -----------------------------------------


def test_cii_embeds_the_same_document(invoice):
    pytest.importorskip("drafthorse")
    from django_xrechnung.cii import render_cii

    invoice.xml_syntax = "cii"
    invoice.save()
    attach(invoice, **embedded())
    invoice.refresh_from_db()
    lines = lines_of(invoice)
    root = etree.fromstring(render_cii(invoice, lines, validate_invoice(invoice, lines)))
    doc = root.find(f".//{{{RAM}}}AdditionalReferencedDocument")
    assert doc.find(f"{{{RAM}}}IssuerAssignedID").text == "ANL-1"
    binary = doc.find(f"{{{RAM}}}AttachmentBinaryObject")
    assert b64decode(binary.text) == PDF_BYTES
    assert binary.get("mimeCode") == "application/pdf"


@pytest.mark.kosit
@pytest.mark.parametrize("syntax", ["ubl", "cii"])
def test_kosit_accepts_an_embedded_attachment(invoice, syntax):
    if syntax == "cii":
        pytest.importorskip("drafthorse")
    invoice.xml_syntax = syntax
    invoice.save()
    attach(invoice, **embedded())
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert "ANL-1" in finished.xml_content
