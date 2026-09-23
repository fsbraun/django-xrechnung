"""The app against a host's own user model (plan 9B).

Run with its own settings, because Django fixes AUTH_USER_MODEL at startup:

    DJANGO_SETTINGS_MODULE=tests.settings_custom_user python -m pytest tests/test_custom_user.py

The host user here has a UUID primary key, which is what catches an assumption
that user ids are integers.
"""

from datetime import date
from decimal import Decimal

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission

from django_xrechnung.models import (
    InvoiceNumberSeries,
    SellerMembership,
    SellerProfile,
    XRechnungInvoice,
    XRechnungLineItem,
)
from django_xrechnung.services import finalize_invoice
from tests.validation_helpers import accepted_validation

# Collected by the ordinary run too, where AUTH_USER_MODEL is Django's own, so
# these skip unless their settings module is in force rather than failing there.
pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(
        settings.AUTH_USER_MODEL != "hostapp.HostUser",
        reason="run with DJANGO_SETTINGS_MODULE=tests.settings_custom_user",
    ),
]


@pytest.fixture
def host_user(db):
    User = get_user_model()
    user = User.objects.create_user(
        username="host", password="x", department="Buchhaltung"
    )
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="django_xrechnung",
            codename__in=[
                "add_xrechnunginvoice",
                "change_xrechnunginvoice",
                "view_xrechnunginvoice",
                "finalize_xrechnunginvoice",
            ],
        )
    )
    return User.objects.get(pk=user.pk)


@pytest.fixture
def accepted(monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )


def make_invoice(owner, **overrides):
    values = {
        "invoice_number": "CU-1",
        "invoice_date": date(2026, 9, 9),
        "service_date": date(2026, 9, 9),
        "due_date": date(2026, 10, 9),
        "supplier_name": "Müller GmbH",
        "supplier_vat_id": "DE123456789",
        "supplier_street": "Musterstraße 1",
        "supplier_postcode": "10115",
        "supplier_city": "Berlin",
        "supplier_contact_name": "Erika Müller",
        "supplier_contact_phone": "+49 30 1234567",
        "supplier_contact_email": "a@b.de",
        "supplier_endpoint": "a@b.de",
        "buyer_name": "Kunde",
        "buyer_street": "Rathausstraße 2",
        "buyer_postcode": "28195",
        "buyer_city": "Bremen",
        "buyer_endpoint": "c@d.de",
        "buyer_reference": "04011000-12345-03",
        "payment_account": "DE89370400440532013000",
        "owner": owner,
    }
    values.update(overrides)
    invoice = XRechnungInvoice.objects.create(**values)
    XRechnungLineItem.objects.create(
        invoice=invoice, position=1, description="Beratung",
        quantity=Decimal("2"), unit_price=Decimal("50"),
    )
    invoice.refresh_from_db()
    return invoice


def test_the_user_model_really_is_the_hosts():
    User = get_user_model()
    assert User._meta.app_label == "hostapp"
    assert User._meta.pk.get_internal_type() == "UUIDField"


def test_an_invoice_can_be_owned_by_a_host_user(host_user):
    invoice = make_invoice(host_user)
    assert invoice.owner_id == host_user.pk
    assert invoice in XRechnungInvoice.objects.visible_to(host_user)


def test_ownership_scoping_works_with_a_uuid_primary_key(host_user):
    User = get_user_model()
    other = User.objects.create_user(username="other", password="x")
    other.user_permissions.add(
        Permission.objects.get(codename="view_xrechnunginvoice")
    )
    other = User.objects.get(pk=other.pk)
    invoice = make_invoice(host_user)
    assert invoice not in XRechnungInvoice.objects.visible_to(other)


def test_seller_membership_works_with_a_host_user(host_user):
    User = get_user_model()
    colleague = User.objects.create_user(username="colleague", password="x")
    colleague.user_permissions.add(
        Permission.objects.get(codename="view_xrechnunginvoice")
    )
    seller = SellerProfile.objects.create(name="Müller", supplier_name="Müller GmbH")
    invoice = make_invoice(host_user, seller=seller)

    colleague = User.objects.get(pk=colleague.pk)
    assert invoice not in XRechnungInvoice.objects.visible_to(colleague)
    SellerMembership.objects.create(seller=seller, user=colleague)
    colleague = User.objects.get(pk=colleague.pk)
    assert invoice in XRechnungInvoice.objects.visible_to(colleague)


def test_an_invoice_can_be_issued_and_numbered(host_user, accepted):
    seller = SellerProfile.objects.create(name="Müller", supplier_name="Müller GmbH")
    InvoiceNumberSeries.objects.create(seller=seller, code="RE", is_default=True)
    invoice = make_invoice(host_user, invoice_number="", seller=seller)
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert finished.invoice_number == "RE-2026-0001"


def test_the_writable_api_accepts_a_host_user(host_user, accepted, client):
    import json

    from django.urls import reverse

    client.force_login(host_user)
    response = client.post(
        reverse("django_xrechnung:api_invoice_create"),
        data=json.dumps(
            {
                "invoice_number": "CU-API",
                "invoice_date": "2026-09-09",
                "supplier_name": "Müller GmbH",
                "buyer_name": "Kunde",
            }
        ),
        content_type="application/json",
    )
    assert response.status_code == 201, response.content
    created = XRechnungInvoice.objects.get(invoice_number="CU-API")
    assert created.owner_id == host_user.pk


def test_an_idempotency_key_is_scoped_to_a_host_user(host_user, client):
    """ApiRequestKey has its own FK to the user model, so it has to cope too."""
    import json

    from django.urls import reverse

    client.force_login(host_user)
    body = {
        "invoice_number": "CU-IDEM",
        "invoice_date": "2026-09-09",
        "supplier_name": "Müller GmbH",
        "buyer_name": "Kunde",
    }
    url = reverse("django_xrechnung:api_invoice_create")
    first = client.post(
        url, data=json.dumps(body), content_type="application/json",
        HTTP_IDEMPOTENCY_KEY="k-1",
    )
    second = client.post(
        url, data=json.dumps(body), content_type="application/json",
        HTTP_IDEMPOTENCY_KEY="k-1",
    )
    assert (first.status_code, second.status_code) == (201, 200)
    assert XRechnungInvoice.objects.filter(invoice_number="CU-IDEM").count() == 1
