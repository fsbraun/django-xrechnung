"""Retiring documents after the retention period, and what a download says then."""

import pytest
from django.urls import reverse

from django_xrechnung.artifacts import read_artifact
from django_xrechnung.models import (
    ReceivedDocument,
    ValidationAttempt,
    XRechnungInvoice,
)
from django_xrechnung.retention import delete_record, retire
from django_xrechnung.services import finalize_invoice
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


@pytest.fixture
def inbox_with_receipt(transactional_db, django_user_model):
    """A receipt with one attempt, ingested the way an integration would."""
    from django.contrib.auth.models import Permission

    from django_xrechnung.inbound import create_inbox, ingest_document

    user = django_user_model.objects.create_user(username="retention-receiver")
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="django_xrechnung",
            codename__in=[
                "add_inbox",
                "view_inbox",
                "add_receiveddocument",
                "view_receiveddocument",
                "add_validationattempt",
                "view_validationattempt",
            ],
        )
    )
    inbox = create_inbox(user=user, name="Retention")
    receipt, _ = ingest_document(inbox.pk, b"<other/>", user=user)
    return receipt, receipt.latest_attempt


@pytest.fixture
def issued(invoice, monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    return invoice


def test_retiring_removes_the_files_and_keeps_the_record(issued):
    storage = issued.xml.storage
    paths = [issued.xml.name, issued.pdf.name, issued.validation_report.name]
    assert all(storage.exists(path) for path in paths)
    digest = issued.xml_sha256

    assert retire(issued) == 3

    assert not any(storage.exists(path) for path in paths)
    stored = XRechnungInvoice.objects.get(pk=issued.pk)
    # The row survives, and so does what it attests: this invoice was issued, and
    # this is what it contained.
    assert stored.status == "finalized"
    assert stored.xml_sha256 == digest and stored.evidence["provenance"] == "issued"
    # Nothing points at a file that is not there any more.
    assert stored.xml.name == "" and stored.pdf.name == ""
    assert read_artifact(stored.xml) == b""


def test_a_retired_invoice_downloads_as_gone_not_as_an_error(client, accountant, issued):
    client.force_login(accountant)
    url = reverse("django_xrechnung:api_invoice_xml", args=[issued.pk])
    assert client.get(url).status_code == 200

    retire(issued)

    for suffix in ("xml", "pdf"):
        response = client.get(
            reverse(f"django_xrechnung:api_invoice_{suffix}", args=[issued.pk])
        )
        assert response.status_code == 410, suffix


def test_a_file_lost_some_other_way_is_also_gone_not_an_error(
    client, accountant, issued
):
    """A path that survives while the file does not must not be a server error."""
    client.force_login(accountant)
    issued.xml.storage.delete(issued.xml.name)
    response = client.get(
        reverse("django_xrechnung:api_invoice_xml", args=[issued.pk])
    )
    assert response.status_code == 410


def test_downloads_are_streamed_not_buffered(client, accountant, issued):
    client.force_login(accountant)
    response = client.get(
        reverse("django_xrechnung:api_invoice_pdf", args=[issued.pk])
    )
    assert response.status_code == 200
    assert response.streaming
    assert b"".join(response.streaming_content).startswith(b"%PDF")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "attachment" in response["Content-Disposition"]


def test_retiring_is_idempotent(issued):
    assert retire(issued) == 3
    assert retire(issued) == 0


def test_deleting_the_record_is_possible_only_through_retention(issued):
    # The ordinary routes still refuse, which is the point of having this one.
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        issued.delete()
    with pytest.raises(ValidationError):
        XRechnungInvoice.objects.filter(pk=issued.pk).delete()

    delete_record(issued)
    assert not XRechnungInvoice.objects.filter(pk=issued.pk).exists()


def test_an_invoice_an_adjustment_still_references_is_not_removed(issued):
    from datetime import date

    from django.db.models import ProtectedError

    from django_xrechnung.services import create_adjustment

    create_adjustment(
        issued,
        invoice_number="CN-1",
        invoice_date=date(2026, 9, 10),
        invoice_type="381",
        adjustment_reason="Storniert",
    )
    with pytest.raises(ProtectedError):
        delete_record(issued)
    assert XRechnungInvoice.objects.filter(pk=issued.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_receipts_and_their_attempts_retire_together(inbox_with_receipt):
    receipt, attempt = inbox_with_receipt
    storage = receipt.original.storage
    original = receipt.original.name
    assert storage.exists(original)

    delete_record(receipt)

    assert not storage.exists(original)
    assert not ReceivedDocument.objects.filter(pk=receipt.pk).exists()
    assert not ValidationAttempt.objects.filter(pk=attempt.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_retiring_a_receipt_keeps_its_evidence(inbox_with_receipt):
    receipt, attempt = inbox_with_receipt
    digest = receipt.sha256

    assert retire(receipt) == 1

    stored = ReceivedDocument.objects.get(pk=receipt.pk)
    assert stored.sha256 == digest and stored.size
    assert stored.original.name == ""
    assert ValidationAttempt.objects.filter(pk=attempt.pk).exists()


def test_a_model_without_documents_is_refused():
    from django_xrechnung.models import XRechnungLineItem

    with pytest.raises(TypeError, match="no retained documents"):
        retire(XRechnungLineItem())


def test_a_storage_that_fails_partway_leaves_a_recoverable_row(issued, monkeypatch):
    """Clearing the paths is transactional, so a half-done retirement is retryable."""
    pdf_path = issued.pdf.name
    real_delete = type(issued.xml.storage).delete

    def flaky(self, name):
        if name.endswith(".pdf"):
            raise OSError("storage refused")
        return real_delete(self, name)

    monkeypatch.setattr(type(issued.xml.storage), "delete", flaky)
    with pytest.raises(OSError):
        retire(issued)

    stored = XRechnungInvoice.objects.get(pk=issued.pk)
    # The PDF is still there and the row still knows where: nothing was lost, and
    # retiring again will finish the job.
    assert stored.pdf.name == pdf_path
    assert stored.pdf.storage.exists(pdf_path)
