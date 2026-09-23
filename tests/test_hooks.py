"""Host hooks and their stated guarantees (F-5.5, plan 9B).

The point of these tests is the difference between the two moments: one can stop
an issuance, the other cannot undo one.
"""

import pytest
from django.core.exceptions import ValidationError

from django_xrechnung.hooks import (
    document_received,
    invoice_finalized,
    invoice_finalizing,
)
from django_xrechnung.models import (
    InvoiceNumberCounter,
    InvoiceNumberSeries,
    SellerProfile,
)
from django_xrechnung.services import finalize_invoice
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def accepted(monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )


@pytest.fixture
def connected():
    """Connect receivers and guarantee they come off again, even if a test fails."""
    registered = []

    def connect(signal, receiver):
        signal.connect(receiver, weak=False)
        registered.append((signal, receiver))
        return receiver

    yield connect
    for signal, receiver in registered:
        signal.disconnect(receiver)


# --- pre-finalization: may refuse ------------------------------------------


def test_a_pre_hook_can_stop_an_issuance(invoice, connected, accepted):
    def refuse(sender, invoice, **kwargs):
        raise ValidationError("The host says no.")

    connected(invoice_finalizing, refuse)
    with pytest.raises(ValidationError, match="The host says no."):
        finalize_invoice(invoice)

    invoice.refresh_from_db()
    assert invoice.status == "draft"
    assert not invoice.xml_sha256


def test_a_refused_issuance_spends_no_number(invoice, connected, accepted):
    seller = SellerProfile.objects.create(name="Müller", supplier_name="Müller")
    series = InvoiceNumberSeries.objects.create(
        seller=seller, code="RE", is_default=True
    )
    invoice.seller = seller
    invoice.invoice_number = ""
    invoice.save()
    invoice.refresh_from_db()

    def refuse(sender, **kwargs):
        raise ValidationError("not yet approved")

    connected(invoice_finalizing, refuse)
    with pytest.raises(ValidationError):
        finalize_invoice(invoice)

    invoice.refresh_from_db()
    assert invoice.invoice_number == ""
    assert not InvoiceNumberCounter.objects.filter(series=series).exists()


def test_a_pre_hook_sees_the_lines_and_totals(invoice, connected, accepted):
    seen = {}

    def observe(sender, invoice, lines, totals, **kwargs):
        seen["lines"] = len(lines)
        seen["payable"] = totals.payable

    connected(invoice_finalizing, observe)
    finalize_invoice(invoice)
    assert seen == {"lines": 1, "payable": invoice.total_amount}


def test_a_pre_hook_may_supply_the_invoice_number(invoice, connected, accepted):
    """It runs before allocation, so a host can number invoices its own way."""
    seller = SellerProfile.objects.create(name="Müller", supplier_name="Müller")
    InvoiceNumberSeries.objects.create(seller=seller, code="RE", is_default=True)
    invoice.seller = seller
    invoice.invoice_number = ""
    invoice.save()
    invoice.refresh_from_db()

    def number(sender, invoice, **kwargs):
        invoice.invoice_number = "HOST-42"

    connected(invoice_finalizing, number)
    assert finalize_invoice(invoice).invoice_number == "HOST-42"


# --- post-commit: cannot undo ----------------------------------------------


def test_a_post_hook_runs_with_the_issued_invoice(invoice, connected, accepted):
    seen = {}

    def observe(sender, invoice, **kwargs):
        seen["number"] = invoice.invoice_number
        seen["status"] = invoice.status

    connected(invoice_finalized, observe)
    finished = finalize_invoice(invoice)
    assert seen == {"number": finished.invoice_number, "status": "finalized"}


def test_a_failing_post_hook_does_not_undo_the_invoice(invoice, connected, accepted, caplog):
    """The invoice is already committed; reporting failure would be a lie."""
    def explode(sender, **kwargs):
        raise RuntimeError("the host's webhook is down")

    connected(invoice_finalized, explode)
    finished = finalize_invoice(invoice)   # must not raise

    finished.refresh_from_db()
    assert finished.status == "finalized"
    assert finished.xml_sha256
    assert "the host's webhook is down" in caplog.text


def test_one_failing_post_hook_does_not_stop_the_others(invoice, connected, accepted):
    ran = []

    def explode(sender, **kwargs):
        ran.append("first")
        raise RuntimeError("down")

    def observe(sender, **kwargs):
        ran.append("second")

    connected(invoice_finalized, explode)
    connected(invoice_finalized, observe)
    finalize_invoice(invoice)
    assert ran == ["first", "second"]


def test_post_hooks_do_not_run_when_issuance_fails(invoice, connected, monkeypatch):
    ran = []

    def observe(sender, **kwargs):
        ran.append("ran")

    connected(invoice_finalized, observe)

    def explode(*args, **kwargs):
        raise RuntimeError("renderer unavailable")

    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", explode)
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    with pytest.raises(RuntimeError):
        finalize_invoice(invoice)
    assert ran == []


def test_repeat_finalization_does_not_announce_a_second_issuance(
    invoice, connected, accepted
):
    ran = []
    connected(invoice_finalized, lambda sender, **kwargs: ran.append("ran"))
    finalize_invoice(invoice)
    finalize_invoice(invoice)
    assert ran == ["ran"], "an already-issued invoice is not issued again"


# --- inbound ---------------------------------------------------------------


def test_receiving_a_document_announces_it(db, django_user_model, connected):
    from django.contrib.auth.models import Permission

    from django_xrechnung.inbound import create_inbox, ingest_document

    user = django_user_model.objects.create_user(username="receiver")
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
    user = django_user_model.objects.get(pk=user.pk)

    seen = {}
    connected(document_received, lambda sender, receipt, **kw: seen.update(pk=receipt.pk))
    inbox = create_inbox(user=user, name="Eingang")
    receipt, created = ingest_document(inbox.pk, b"<other/>", user=user)
    assert created
    assert seen == {"pk": receipt.pk}


def test_a_duplicate_receipt_is_not_announced_again(db, django_user_model, connected):
    """Ingestion is idempotent, so the same bytes must not look like a new arrival."""
    from django.contrib.auth.models import Permission

    from django_xrechnung.inbound import create_inbox, ingest_document

    user = django_user_model.objects.create_user(username="receiver2")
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
    user = django_user_model.objects.get(pk=user.pk)

    announced = []
    connected(document_received, lambda sender, **kw: announced.append(1))
    inbox = create_inbox(user=user, name="Eingang")
    ingest_document(inbox.pk, b"<other/>", user=user)
    ingest_document(inbox.pk, b"<other/>", user=user)
    assert announced == [1]
