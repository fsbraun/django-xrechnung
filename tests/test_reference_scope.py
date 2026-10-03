"""A writer may only reference sellers, series and invoices that are theirs to use.

Regression tests for 0.3.0, where the JSON API accepted any seller, series or
preceding invoice by id and the admin offered every number series.
"""

import json

import pytest
from django.contrib import admin as django_admin
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory
from django.urls import reverse

from django_xrechnung.admin import XRechnungInvoiceAdmin
from django_xrechnung.models import (
    InvoiceNumberSeries,
    SellerMembership,
    SellerProfile,
    XRechnungInvoice,
)
from django_xrechnung.services import finalize_invoice
from tests.test_api_write import LINES, api_user, create
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(django_user_model, invoice_factory, monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *a, **k: b"pdf")
    mine = SellerProfile.objects.create(name="Mine")
    theirs = SellerProfile.objects.create(name="Theirs")
    writer = api_user(django_user_model, "writer", finalize=True)
    SellerMembership.objects.create(seller=mine, user=writer)
    other = api_user(django_user_model, "other")
    their_invoice = finalize_invoice(
        invoice_factory(owner=other, seller=theirs, invoice_number="THEIRS-1")
    )
    my_invoice = finalize_invoice(
        invoice_factory(owner=writer, seller=mine, invoice_number="MINE-1")
    )
    client = Client()
    client.force_login(writer)
    return {
        "writer": writer,
        "client": client,
        "mine": mine,
        "theirs": theirs,
        "my_series": InvoiceNumberSeries.objects.create(
            seller=mine, code="MI", pattern="MI-{counter:04d}"
        ),
        "their_series": InvoiceNumberSeries.objects.create(
            seller=theirs, code="TH", pattern="TH-{counter:04d}", is_default=True
        ),
        "legacy": InvoiceNumberSeries.objects.create(
            seller=None, code="LEG", pattern="LEG-{counter:04d}"
        ),
        "their_invoice": their_invoice,
        "my_invoice": my_invoice,
    }


def adjustment_of(invoice):
    return {
        "invoice_type": "384",
        "preceding_invoice": invoice.pk,
        "adjustment_reason": "Korrektur",
        "invoice_date": "2026-09-10",
    }


# JSON API


@pytest.mark.parametrize(
    "field,refused",
    [
        ("seller", lambda w: {"seller": w["theirs"].pk}),
        ("series", lambda w: {"seller": w["mine"].pk, "series": w["their_series"].pk}),
    ],
)
def test_api_refuses_references_the_writer_may_not_use(world, field, refused):
    response = create(world["client"], invoice_number="X-1", **refused(world))
    assert response.status_code == 400
    assert field in response.json()["detail"]
    assert not XRechnungInvoice.objects.filter(invoice_number="X-1").exists()


def adjust(client, pk, number):
    body = {
        "invoice_number": number,
        "invoice_date": "2026-09-10",
        "invoice_type": "384",
        "adjustment_reason": "Korrektur",
    }
    return client.post(
        reverse("django_xrechnung:api_invoice_adjust", args=[pk]),
        json.dumps(body),
        content_type="application/json",
    )


def test_api_answers_foreign_and_missing_invoices_alike(world):
    foreign = adjust(world["client"], world["their_invoice"].pk, "X-1")
    missing = adjust(world["client"], 999999, "X-2")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    # Nothing about the other tenant's invoice leaks into the answer.
    assert "THEIRS-1" not in foreign.content.decode()
    assert not XRechnungInvoice.objects.filter(invoice_number__in=["X-1", "X-2"]).exists()


def test_api_update_refuses_foreign_references(world):
    created = create(world["client"], invoice_number="X-1", seller=world["mine"].pk)
    assert created.status_code == 201
    url = reverse("django_xrechnung:api_invoice_update", args=[created.json()["id"]])
    for body in (
        {"seller": world["theirs"].pk},
        {"series": world["their_series"].pk},
        adjustment_of(world["their_invoice"]),
    ):
        response = world["client"].patch(url, json.dumps(body), content_type="application/json")
        assert response.status_code == 400, body
    invoice = XRechnungInvoice.objects.get(invoice_number="X-1")
    assert (invoice.seller_id, invoice.series_id, invoice.preceding_invoice_id) == (
        world["mine"].pk,
        None,
        None,
    )


def test_api_accepts_the_writers_own_references(world):
    numbered = create(
        world["client"], invoice_number="", seller=world["mine"].pk, series=world["my_series"].pk
    )
    assert numbered.status_code == 201
    pk = numbered.json()["id"]
    world["client"].put(
        reverse("django_xrechnung:api_invoice_lines", args=[pk]),
        json.dumps(LINES),
        content_type="application/json",
    )
    finished = world["client"].post(reverse("django_xrechnung:api_invoice_finalize", args=[pk]))
    assert finished.json()["invoice_number"] == "MI-0001"
    legacy = create(world["client"], invoice_number="X-2", series=world["legacy"].pk)
    assert legacy.status_code == 201
    correction = adjust(world["client"], world["my_invoice"].pk, "X-3")
    assert correction.status_code == 201


def test_manage_all_may_use_any_seller_and_series(world, django_user_model):
    world["writer"].user_permissions.add(
        Permission.objects.get(codename="manage_all_invoices")
    )
    client = Client()
    client.force_login(django_user_model.objects.get(pk=world["writer"].pk))
    response = create(
        client, invoice_number="X-1", seller=world["theirs"].pk, series=world["their_series"].pk
    )
    assert response.status_code == 201


# Admin


def admin_choices(user, field):
    request = RequestFactory().get("/")
    request.user = user
    model_admin = XRechnungInvoiceAdmin(XRechnungInvoice, django_admin.site)
    formfield = model_admin.formfield_for_foreignkey(
        XRechnungInvoice._meta.get_field(field), request
    )
    return set(formfield.queryset)


def test_admin_offers_only_usable_references(world):
    writer = world["writer"]
    assert admin_choices(writer, "seller") == {world["mine"]}
    assert admin_choices(writer, "series") == {world["my_series"], world["legacy"]}
    assert admin_choices(writer, "preceding_invoice") == {world["my_invoice"]}


def test_inactive_sellers_are_visible_but_not_usable(world):
    world["mine"].is_active = False
    world["mine"].save()
    assert world["mine"] in SellerProfile.objects.visible_to(world["writer"])
    assert world["mine"] not in SellerProfile.objects.usable_by(world["writer"])
    assert world["my_series"] not in InvoiceNumberSeries.objects.usable_by(world["writer"])


# Model


def test_a_series_must_belong_to_the_invoices_seller(world, invoice_factory):
    """Holds for every caller, trusted Python included, not only the adapters."""
    invoice = invoice_factory(owner=world["writer"], seller=world["mine"])
    invoice.series = world["their_series"]
    with pytest.raises(ValidationError) as error:
        invoice.full_clean()
    assert "series" in error.value.message_dict
    invoice.series = world["my_series"]
    invoice.full_clean()
    invoice.series = world["legacy"]
    invoice.full_clean()
    # A seller-less invoice cannot borrow a seller's series either.
    invoice.seller = None
    invoice.series = world["my_series"]
    with pytest.raises(ValidationError):
        invoice.full_clean()
