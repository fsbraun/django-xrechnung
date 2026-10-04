"""Credit notes and corrections come from create_adjustment, through every door."""

import json
from datetime import date

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.urls import reverse

from django_xrechnung.models import XRechnungInvoice
from django_xrechnung.services import (
    create_adjustment,
    create_draft,
    finalize_invoice,
    update_draft,
)
from tests.test_api_write import DRAFT, api_user, create
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db

BODY = {
    "invoice_number": "KOR-1",
    "invoice_date": "2026-09-10",
    "invoice_type": "384",
    "adjustment_reason": "Adresse korrigiert",
}


@pytest.fixture
def issue(monkeypatch):
    monkeypatch.setattr("django_xrechnung.validation.validate_generated", accepted_validation)
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *a, **k: b"pdf")
    return finalize_invoice


@pytest.fixture
def writer(django_user_model):
    return api_user(django_user_model, "writer", finalize=True)


@pytest.fixture
def client_for(writer):
    client = Client()
    client.force_login(writer)
    return client


@pytest.fixture
def issued(invoice_factory, writer, issue):
    return issue(invoice_factory(owner=writer))


def adjust(client, pk, body=BODY, **extra):
    return client.post(
        reverse("django_xrechnung:api_invoice_adjust", args=[pk]),
        json.dumps(body),
        content_type="application/json",
        **extra,
    )


# The endpoint


def test_a_correction_copies_the_invoice(client_for, issued):
    response = adjust(client_for, issued.pk)
    assert response.status_code == 201, response.content
    draft = XRechnungInvoice.objects.get(pk=response.json()["id"])
    assert (draft.status, draft.invoice_type, draft.preceding_invoice) == (
        "draft",
        "384",
        issued,
    )
    assert draft.line_items.count() == issued.line_items.count()
    assert draft.total_amount == issued.total_amount


def test_a_credit_note_clears_the_payment_details(client_for, issued):
    response = adjust(client_for, issued.pk, {**BODY, "invoice_type": "381"})
    assert response.status_code == 201, response.content
    draft = XRechnungInvoice.objects.get(pk=response.json()["id"])
    assert (draft.invoice_type, draft.payment_account, draft.payment_terms) == ("381", "", "")


def test_a_retry_with_the_same_key_returns_the_same_draft(client_for, issued):
    first = adjust(client_for, issued.pk, HTTP_IDEMPOTENCY_KEY="adjust-once")
    again = adjust(client_for, issued.pk, HTTP_IDEMPOTENCY_KEY="adjust-once")
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    assert XRechnungInvoice.objects.filter(invoice_number="KOR-1").count() == 1


@pytest.mark.parametrize(
    "body,field",
    [
        ({k: v for k, v in BODY.items() if k != "adjustment_reason"}, "adjustment_reason"),
        ({**BODY, "invoice_date": "10.09.2026"}, "invoice_date"),
        # Well formed but impossible: Django's parser raises instead of returning None.
        ({**BODY, "invoice_date": "2026-02-30"}, "invoice_date"),
        ({**BODY, "invoice_date": 20260910}, "invoice_date"),
        ({**BODY, "buyer_name": "Someone else"}, "buyer_name"),
        ({**BODY, "invoice_type": "380"}, "381"),
    ],
)
def test_bad_requests_are_refused_and_create_nothing(client_for, issued, body, field):
    response = adjust(client_for, issued.pk, body)
    assert response.status_code == 400
    assert field in response.content.decode()
    assert not XRechnungInvoice.objects.filter(preceding_invoice=issued).exists()


def test_drafts_cannot_be_adjusted(client_for, invoice_factory, writer):
    draft = invoice_factory(owner=writer)
    assert adjust(client_for, draft.pk).status_code == 404


def test_adjusting_needs_create_permission(django_user_model, issued, writer):
    writer.user_permissions.remove(Permission.objects.get(codename="add_xrechnunginvoice"))
    client = Client()
    client.force_login(django_user_model.objects.get(pk=writer.pk))
    assert adjust(client, issued.pk).status_code == 403


# create/ and update/ make ordinary invoices only


@pytest.mark.parametrize(
    "extra",
    [{"invoice_type": "384"}, {"invoice_type": "381"}, {"preceding_invoice": 1}],
)
def test_create_refuses_corrections_and_points_to_adjust(client_for, extra):
    response = create(client_for, **extra)
    assert response.status_code == 400
    assert "adjust/" in response.content.decode()
    assert not XRechnungInvoice.objects.exists()


def test_create_still_accepts_an_explicit_ordinary_invoice(client_for):
    assert create(client_for, invoice_type="380").status_code == 201


def test_update_cannot_turn_an_invoice_into_a_correction(client_for, issued):
    created = create(client_for).json()
    url = reverse("django_xrechnung:api_invoice_update", args=[created["id"]])
    for body in ({"invoice_type": "384"}, {"preceding_invoice": issued.pk}):
        response = client_for.patch(url, json.dumps(body), content_type="application/json")
        assert response.status_code == 400, body
    # Repeating the current value is not a change.
    same = client_for.patch(url, json.dumps({"invoice_type": "380"}), content_type="application/json")
    assert same.status_code == 200


# The service


def test_create_adjustment_acting_as_a_user(django_user_model, invoice_factory, issue, writer):
    other = api_user(django_user_model, "other")
    theirs = issue(invoice_factory(owner=other, invoice_number="THEIRS-1"))
    mine = issue(invoice_factory(owner=writer, invoice_number="MINE-1"))
    kwargs = {
        "invoice_date": date(2026, 9, 10),
        "invoice_type": "384",
        "adjustment_reason": "Korrektur",
    }
    for source in (theirs, theirs.pk, 999999):
        with pytest.raises(PermissionDenied):
            create_adjustment(source, invoice_number="K-X", actor=writer, **kwargs)
    draft = create_adjustment(mine.pk, invoice_number="K-1", actor=writer, **kwargs)
    assert draft.preceding_invoice == mine
    # Trusted code still adjusts anything, as before.
    assert create_adjustment(theirs, invoice_number="K-2", **kwargs).preceding_invoice == theirs


def test_create_draft_makes_ordinary_invoices_only(issued):
    with pytest.raises(ValidationError, match="create_adjustment"):
        create_draft({**DRAFT, "invoice_type": "384", "preceding_invoice": issued})


def test_update_draft_keeps_the_document_type(invoice, issued):
    with pytest.raises(ValidationError) as error:
        update_draft(invoice, {"invoice_type": "381", "preceding_invoice": issued})
    assert set(error.value.message_dict) == {"invoice_type", "preceding_invoice"}


# The admin's ordinary add form


def test_admin_add_form_ignores_a_forged_correction(client, accountant, invoice, issued):
    """Corrections come only from the adjust action, even for a hand-made POST."""
    from tests.test_admin import admin_url, form_data

    client.force_login(accountant)
    data = form_data(invoice)
    data.update(invoice_number="FORGED-1", invoice_type="384", preceding_invoice=issued.pk,
                adjustment_reason="Sneaky")
    response = client.post(admin_url("add"), data)
    assert response.status_code == 302
    created = XRechnungInvoice.objects.get(invoice_number="FORGED-1")
    assert (created.invoice_type, created.preceding_invoice, created.adjustment_reason) == (
        "380",
        None,
        "",
    )


# Idempotent replays


def test_a_replay_is_refused_once_the_draft_is_out_of_reach(
    django_user_model, invoice_factory, issue
):
    """Replaying a key must not hand back what the user may no longer see."""
    from django_xrechnung.models import SellerMembership, SellerProfile

    owner = api_user(django_user_model, "owner")
    member = api_user(django_user_model, "member")
    seller = SellerProfile.objects.create(name="Shared")
    membership = SellerMembership.objects.create(seller=seller, user=member)
    issued = issue(invoice_factory(owner=owner, seller=seller))
    client = Client()
    client.force_login(member)
    first = adjust(client, issued.pk, HTTP_IDEMPOTENCY_KEY="k-1")
    assert first.status_code == 201, first.content
    membership.delete()
    again = adjust(client, issued.pk, HTTP_IDEMPOTENCY_KEY="k-1")
    assert again.status_code == 404
    assert str(first.json()["id"]) not in again.content.decode()


def test_a_create_replay_is_refused_once_the_draft_is_out_of_reach(
    django_user_model, client_for, writer
):
    first = create(client_for, invoice_number="R-1", HTTP_IDEMPOTENCY_KEY="c-1")
    assert first.status_code == 201
    draft = XRechnungInvoice.objects.get(pk=first.json()["id"])
    draft.owner = api_user(django_user_model, "new-owner")
    draft.save()
    again = create(client_for, invoice_number="R-1", HTTP_IDEMPOTENCY_KEY="c-1")
    assert again.status_code == 404
