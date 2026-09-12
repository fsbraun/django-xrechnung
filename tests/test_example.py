from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError

from django_xrechnung.artifacts import read_artifact
from django_xrechnung.models import XRechnungInvoice
from django_xrechnung.validation import ValidatorUnavailable
from example.demo.first_invoice import create_demo_invoice
from example.demo.management.commands.create_demo_invoice import Command
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo_owner(django_user_model):
    return django_user_model.objects.create_superuser(
        "demo-owner", "demo@example.org", "test-password"
    )


@pytest.fixture
def demo_runtime(settings, tmp_path, monkeypatch):
    settings.DATA_DIR = tmp_path
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *args: b"%PDF-demo")


def test_demo_requires_existing_superuser(accountant):
    with pytest.raises(ValidationError, match="active superuser"):
        create_demo_invoice(accountant)
    assert not XRechnungInvoice.objects.exists()


def test_validator_failure_rolls_back_fixture(demo_owner, monkeypatch):
    def fail(xml, **kwargs):
        raise ValidatorUnavailable("Unavailable for test")

    monkeypatch.setattr("django_xrechnung.validation.validate_generated", fail)
    with pytest.raises(ValidatorUnavailable):
        create_demo_invoice(demo_owner)
    assert not XRechnungInvoice.objects.exists()


def test_command_creates_documents_and_rejects_duplicates(
    demo_runtime, demo_owner, tmp_path
):
    output = StringIO()
    call_command(Command(), owner="demo-owner", stdout=output)
    invoice = XRechnungInvoice.objects.get()
    assert invoice.total_amount == 226
    assert "finalized 226.00" in output.getvalue()
    assert (
        tmp_path / "invoices" / f"invoice-{invoice.pk}.xml"
    ).read_text() == invoice.xml_content
    assert (tmp_path / "invoices" / f"invoice-{invoice.pk}.pdf").read_bytes() == bytes(
        invoice.pdf_content
    )
    original = invoice.xml_content
    with pytest.raises(CommandError, match="already exists"):
        call_command(Command(), owner="demo-owner")
    invoice.refresh_from_db()
    assert invoice.xml_content == original and XRechnungInvoice.objects.count() == 1


def test_export_failure_keeps_finalized_documents(demo_runtime, demo_owner, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("Keep this file")
    with pytest.raises(CommandError, match="finalized, but file export failed"):
        call_command(Command(), owner="demo-owner", output_dir=blocked)
    assert XRechnungInvoice.objects.get().status == "finalized"
    assert blocked.read_text() == "Keep this file"


def test_missing_owner_fails_without_creating_invoice(demo_runtime):
    with pytest.raises(CommandError, match="active superuser"):
        call_command(Command(), owner="missing")
    assert not XRechnungInvoice.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_receive_demo_preserves_first_attempt(demo_runtime, demo_owner):
    from django_xrechnung.models import ReceivedDocument
    from example.demo.management.commands.receive_demo_invoice import (
        Command as ReceiveCommand,
    )

    invoice = create_demo_invoice(demo_owner)
    output = StringIO()
    call_command(ReceiveCommand(), owner=demo_owner.username, stdout=output)
    receipt = ReceivedDocument.objects.get()
    assert read_artifact(receipt.original) == invoice.xml_content.encode("utf-8")
    assert receipt.attempts.count() == 2
    assert all(a.reconciliation_state == "accepted" for a in receipt.attempts.all())
    assert "created=False" in output.getvalue()
    with pytest.raises(CommandError):
        call_command(ReceiveCommand(), owner="missing")
