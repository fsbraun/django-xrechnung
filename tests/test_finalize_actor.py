"""finalize_invoice(actor=): who may issue, checked on the locked invoice."""

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.urls import reverse

from django_xrechnung import policy
from django_xrechnung.models import XRechnungInvoice
from django_xrechnung.services import finalize_invoice
from tests.test_api_write import api_user
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def fast_issuance(monkeypatch):
    monkeypatch.setattr("django_xrechnung.validation.validate_generated", accepted_validation)
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *a, **k: b"pdf")


@pytest.fixture
def issuer(django_user_model):
    return api_user(django_user_model, "issuer", finalize=True)


@pytest.fixture
def editor(django_user_model):
    return api_user(django_user_model, "editor")


def test_an_issuer_finalizes_their_invoice_by_object_or_key(issuer, invoice_factory):
    first, second = invoice_factory(owner=issuer), invoice_factory(owner=issuer)
    assert finalize_invoice(first, actor=issuer).status == "finalized"
    assert finalize_invoice(second.pk, actor=issuer).status == "finalized"


def test_finalizing_needs_the_finalize_permission(editor, invoice_factory):
    draft = invoice_factory(owner=editor)
    assert not policy.allowed(editor, policy.FINALIZE)
    with pytest.raises(PermissionDenied):
        finalize_invoice(draft, actor=editor)
    draft.refresh_from_db()
    assert draft.status == "draft"


def test_invisible_and_missing_invoices_look_the_same(issuer, invoice):
    for target in (invoice, invoice.pk, 999999):
        with pytest.raises(PermissionDenied):
            finalize_invoice(target, actor=issuer)
    invoice.refresh_from_db()
    assert invoice.status == "draft"


def test_a_finalized_invoice_is_not_handed_to_someone_who_cannot_see_it(issuer, invoice):
    """A repeated call returns the stored documents, but only to whoever may see them."""
    finalize_invoice(invoice)
    with pytest.raises(PermissionDenied):
        finalize_invoice(invoice, actor=issuer)


def test_trusted_code_is_unchanged(invoice):
    assert finalize_invoice(invoice).status == "finalized"
    with pytest.raises(XRechnungInvoice.DoesNotExist):
        finalize_invoice(999999)
    with pytest.raises(ValidationError):
        finalize_invoice("not an invoice")


def test_the_api_answers_invisible_invoices_with_not_found(issuer, invoice):
    client = Client()
    client.force_login(issuer)
    response = client.post(reverse("django_xrechnung:api_invoice_finalize", args=[invoice.pk]))
    assert response.status_code == 404
    invoice.refresh_from_db()
    assert invoice.status == "draft"
