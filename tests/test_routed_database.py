"""The app's tables in a database of their own (plan 9B).

Run with its own settings, because routing is configured at startup:

    DJANGO_SETTINGS_MODULE=tests.settings_routed python -m pytest tests/test_routed_database.py

What matters is not merely that it works, but that **everything the app owns lands
together**. An invoice, its lines, its number counter and its evidence are one
transaction's worth of state; split across databases they could not be committed
atomically, and claiming otherwise would be pretending a distributed transaction
exists.
"""

from datetime import date
from decimal import Decimal

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connections

from django_xrechnung.models import (
    InvoiceNumberCounter,
    InvoiceNumberSeries,
    SellerProfile,
    XRechnungInvoice,
    XRechnungLineItem,
)
from django_xrechnung.services import finalize_invoice
from tests.settings_routed import INVOICE_DATABASE
from tests.validation_helpers import accepted_validation

# Collected by the ordinary single-database run too, so these skip unless the
# routed settings are in force rather than failing there.
_routed = INVOICE_DATABASE in settings.DATABASES

pytestmark = [
    pytest.mark.skipif(
        not _routed,
        reason="run with DJANGO_SETTINGS_MODULE=tests.settings_routed",
    ),
    pytest.mark.django_db(
        databases=["default", INVOICE_DATABASE] if _routed else ["default"]
    ),
]


@pytest.fixture
def user(db):
    User = get_user_model()
    user = User.objects.create_user(username="routed", password="x")
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="django_xrechnung",
            codename__in=[
                "view_xrechnunginvoice",
                "change_xrechnunginvoice",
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
        "invoice_number": "RT-1",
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


def rows_in(alias, table):
    with connections[alias].cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=%s",
            [table],
        )
        if not cursor.fetchone()[0]:
            return None          # the table does not exist on this database at all
        cursor.execute(f"SELECT count(*) FROM {table}")
        return cursor.fetchone()[0]


def test_the_router_is_actually_in_effect():
    from django.db import router

    assert router.db_for_write(XRechnungInvoice) == INVOICE_DATABASE


def test_invoices_are_written_to_the_routed_database(user):
    make_invoice(user)
    assert rows_in(INVOICE_DATABASE, "django_xrechnung_xrechnunginvoice") == 1
    # Not merely empty on default: the table is not created there at all.
    assert rows_in("default", "django_xrechnung_xrechnunginvoice") is None


def test_lines_land_with_their_invoice(user):
    make_invoice(user)
    assert rows_in(INVOICE_DATABASE, "django_xrechnung_xrechnunglineitem") == 1
    assert rows_in("default", "django_xrechnung_xrechnunglineitem") is None


def test_an_invoice_can_be_issued_on_the_routed_database(user, accepted):
    invoice = make_invoice(user)
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert finished.xml_sha256


def test_the_number_counter_lands_with_the_invoices(user, accepted):
    """The counter is locked in the issuing transaction, so it cannot live apart."""
    seller = SellerProfile.objects.create(name="Müller", supplier_name="Müller GmbH")
    InvoiceNumberSeries.objects.create(seller=seller, code="RE", is_default=True)
    invoice = make_invoice(user, invoice_number="", seller=seller)
    finalize_invoice(invoice)

    assert InvoiceNumberCounter.objects.count() == 1
    assert rows_in(INVOICE_DATABASE, "django_xrechnung_invoicenumbercounter") == 1
    assert rows_in("default", "django_xrechnung_invoicenumbercounter") is None


def test_evidence_lands_with_the_invoice(user, accepted):
    invoice = make_invoice(user)
    finished = finalize_invoice(invoice)
    # Evidence is a column on the invoice row, so "with the invoice" is literal.
    assert finished.evidence
    stored = XRechnungInvoice.objects.using(INVOICE_DATABASE).get(pk=finished.pk)
    assert stored.evidence == finished.evidence


def test_everything_the_app_owns_is_on_one_database():
    """The guarantee, stated directly rather than inferred from the tests above."""
    from django.apps import apps
    from django.db import router

    targets = {
        model.__name__: router.db_for_write(model)
        for model in apps.get_app_config("django_xrechnung").get_models()
    }
    assert set(targets.values()) == {INVOICE_DATABASE}, targets


def test_the_writable_api_works_against_the_routed_database(user, accepted, client):
    import json

    from django.urls import reverse

    user.user_permissions.add(
        Permission.objects.get(codename="add_xrechnunginvoice")
    )
    user = get_user_model().objects.get(pk=user.pk)
    client.force_login(user)
    response = client.post(
        reverse("django_xrechnung:api_invoice_create"),
        data=json.dumps(
            {
                "invoice_number": "RT-API",
                "invoice_date": "2026-09-09",
                "supplier_name": "Müller GmbH",
                "buyer_name": "Kunde",
            }
        ),
        content_type="application/json",
    )
    assert response.status_code == 201, response.content
    assert (
        XRechnungInvoice.objects.using(INVOICE_DATABASE)
        .filter(invoice_number="RT-API")
        .exists()
    )
