"""Writable draft/line/finalize endpoints (F-5.7, plan 9B).

What these check is mostly what the API *refuses*: fields it must not let a caller
write, edits based on a version that has moved on, retries that would act twice,
and requests from someone who should not see the invoice at all.
"""

import json

import pytest
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from django_xrechnung.models import (
    InvoiceNumberSeries,
    SellerMembership,
    SellerProfile,
    XRechnungInvoice,
)
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db

DRAFT = {
    "invoice_number": "API-1",
    "invoice_date": "2026-09-09",
    "service_date": "2026-09-09",
    "due_date": "2026-10-09",
    "supplier_name": "Müller & Söhne GmbH",
    "supplier_vat_id": "DE123456789",
    "supplier_street": "Musterstraße 1",
    "supplier_postcode": "10115",
    "supplier_city": "Berlin",
    "supplier_contact_name": "Erika Müller",
    "supplier_contact_phone": "+49 30 1234567",
    "supplier_contact_email": "rechnung@example.org",
    "supplier_endpoint": "rechnung@example.org",
    "buyer_name": "Beispielverwaltung",
    "buyer_street": "Rathausstraße 2",
    "buyer_postcode": "28195",
    "buyer_city": "Bremen",
    "buyer_endpoint": "eingang@example.org",
    "buyer_reference": "04011000-12345-03",
    "payment_account": "DE89370400440532013000",
}

LINES = {
    "lines": [
        {
            "description": "Beratung",
            "quantity": "2",
            "unit_price": "50",
            "unit_code": "HUR",
        }
    ]
}


def api_user(django_user_model, username="api", *, finalize=False):
    codenames = [
        "add_xrechnunginvoice",
        "change_xrechnunginvoice",
        "view_xrechnunginvoice",
    ]
    if finalize:
        codenames.append("finalize_xrechnunginvoice")
    user = django_user_model.objects.create_user(username=username, password="x")
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="django_xrechnung", codename__in=codenames
        )
    )
    return django_user_model.objects.get(pk=user.pk)


@pytest.fixture
def writer(django_user_model):
    return api_user(django_user_model, finalize=True)


@pytest.fixture
def client_for(writer):
    client = Client()
    client.force_login(writer)
    return client


@pytest.fixture
def accepted(monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )


def post(client, name, body=None, args=(), **extra):
    return client.post(
        reverse(f"django_xrechnung:{name}", args=args),
        data=json.dumps(body or {}),
        content_type="application/json",
        **extra,
    )


def create(client, **overrides):
    """Body fields and request extras arrive as one kwargs bag, so split them:
    HTTP_* belongs in the environ, everything else in the JSON body."""
    extra = {k: v for k, v in overrides.items() if k.startswith("HTTP_")}
    body = {k: v for k, v in overrides.items() if not k.startswith("HTTP_")}
    return post(client, "api_invoice_create", {**DRAFT, **body}, **extra)


# --- creating --------------------------------------------------------------


def test_a_draft_can_be_created(client_for):
    response = create(client_for)
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["invoice_number"] == "API-1"
    assert body["status"] == "draft"
    assert "updated_at" in body, "clients need this to make a safe edit later"
    assert XRechnungInvoice.objects.get(invoice_number="API-1").owner.username == "api"


@pytest.mark.parametrize(
    "field",
    ["status", "total_amount", "net_amount", "xml_sha256", "evidence", "finalized_at"],
)
def test_protected_fields_cannot_be_written(client_for, field):
    """None of these are things a request gets to assert about an invoice."""
    response = create(client_for, **{field: "x"})
    assert response.status_code == 400
    assert field in json.dumps(response.json())


def test_unknown_fields_are_refused_rather_than_ignored(client_for):
    response = create(client_for, nonsense="x")
    assert response.status_code == 400
    assert "nonsense" in json.dumps(response.json())


def test_invalid_data_is_reported_per_field(client_for):
    response = create(client_for, supplier_endpoint="not-an-email")
    assert response.status_code == 400
    assert "supplier_endpoint" in json.dumps(response.json()["detail"])


def test_a_non_json_body_is_refused(client_for):
    response = client_for.post(
        reverse("django_xrechnung:api_invoice_create"),
        data="not json",
        content_type="application/json",
    )
    assert response.status_code == 400


# --- idempotency -----------------------------------------------------------


def test_a_retried_creation_does_not_make_a_second_invoice(client_for):
    first = create(client_for, HTTP_IDEMPOTENCY_KEY="abc-123")
    second = create(client_for, HTTP_IDEMPOTENCY_KEY="abc-123")
    assert first.status_code == 201
    assert second.status_code == 200, "a replay is not a creation"
    assert first.json()["id"] == second.json()["id"]
    assert XRechnungInvoice.objects.filter(invoice_number="API-1").count() == 1


def test_without_a_key_a_repeat_is_a_second_request(client_for):
    assert create(client_for).status_code == 201
    # The same invoice number, so the second one is refused on its own merits
    # rather than silently succeeding.
    assert create(client_for).status_code == 400


def test_one_users_key_does_not_replay_for_another(client_for, django_user_model):
    create(client_for, HTTP_IDEMPOTENCY_KEY="shared")
    other = Client()
    other.force_login(api_user(django_user_model, "second", finalize=True))
    response = post(
        other,
        "api_invoice_create",
        {**DRAFT, "invoice_number": "API-2"},
        HTTP_IDEMPOTENCY_KEY="shared",
    )
    assert response.status_code == 201, "keys are scoped per user"
    assert response.json()["invoice_number"] == "API-2"


# --- editing ---------------------------------------------------------------


def test_a_draft_can_be_edited(client_for):
    created = create(client_for).json()
    response = client_for.patch(
        reverse("django_xrechnung:api_invoice_update", args=[created["id"]]),
        data=json.dumps({"buyer_name": "Anderer Käufer"}),
        content_type="application/json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["buyer_name"] == "Anderer Käufer"


def test_a_stale_edit_is_refused(client_for):
    created = create(client_for).json()
    stale = created["updated_at"]
    # Someone else changes it in between.
    invoice = XRechnungInvoice.objects.get(pk=created["id"])
    invoice.buyer_name = "Zwischendurch geändert"
    invoice.save()

    response = client_for.patch(
        reverse("django_xrechnung:api_invoice_update", args=[created["id"]]),
        data=json.dumps(
            {"buyer_name": "Mein Wert", "expected_updated_at": stale}
        ),
        content_type="application/json",
    )
    assert response.status_code == 409
    invoice.refresh_from_db()
    assert invoice.buyer_name == "Zwischendurch geändert", "the write was not applied"


def test_a_fresh_edit_with_the_current_version_succeeds(client_for):
    created = create(client_for).json()
    response = client_for.patch(
        reverse("django_xrechnung:api_invoice_update", args=[created["id"]]),
        data=json.dumps(
            {"buyer_name": "Neuer Name", "expected_updated_at": created["updated_at"]}
        ),
        content_type="application/json",
    )
    assert response.status_code == 200


def test_a_malformed_version_token_is_refused(client_for):
    created = create(client_for).json()
    response = client_for.patch(
        reverse("django_xrechnung:api_invoice_update", args=[created["id"]]),
        data=json.dumps({"expected_updated_at": "yesterday"}),
        content_type="application/json",
    )
    assert response.status_code == 400


# --- lines -----------------------------------------------------------------


def test_lines_can_be_set_and_totals_follow(client_for):
    created = create(client_for).json()
    response = client_for.put(
        reverse("django_xrechnung:api_invoice_lines", args=[created["id"]]),
        data=json.dumps(LINES),
        content_type="application/json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["net_amount"] == "100.00"
    assert response.json()["total_amount"] == "119.00"


def test_sending_lines_again_replaces_rather_than_appends(client_for):
    created = create(client_for).json()
    url = reverse("django_xrechnung:api_invoice_lines", args=[created["id"]])
    for _ in range(2):
        client_for.put(url, data=json.dumps(LINES), content_type="application/json")
    assert XRechnungInvoice.objects.get(pk=created["id"]).line_items.count() == 1


def test_a_calculated_line_field_cannot_be_written(client_for):
    created = create(client_for).json()
    response = client_for.put(
        reverse("django_xrechnung:api_invoice_lines", args=[created["id"]]),
        data=json.dumps(
            {"lines": [{**LINES["lines"][0], "line_total": "999999"}]}
        ),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert "line_total" in json.dumps(response.json())


def test_lines_must_be_a_list(client_for):
    created = create(client_for).json()
    response = client_for.put(
        reverse("django_xrechnung:api_invoice_lines", args=[created["id"]]),
        data=json.dumps({"lines": "Beratung"}),
        content_type="application/json",
    )
    assert response.status_code == 400


# --- finalizing ------------------------------------------------------------


def test_a_draft_can_be_issued(client_for, accepted):
    created = create(client_for).json()
    client_for.put(
        reverse("django_xrechnung:api_invoice_lines", args=[created["id"]]),
        data=json.dumps(LINES),
        content_type="application/json",
    )
    response = post(client_for, "api_invoice_finalize", args=[created["id"]])
    assert response.status_code == 200, response.content
    assert response.json()["status"] == "finalized"
    assert response.json()["xml_sha256"]


def test_issuing_twice_returns_the_same_artifacts(client_for, accepted):
    created = create(client_for).json()
    client_for.put(
        reverse("django_xrechnung:api_invoice_lines", args=[created["id"]]),
        data=json.dumps(LINES),
        content_type="application/json",
    )
    first = post(client_for, "api_invoice_finalize", args=[created["id"]]).json()
    second = post(client_for, "api_invoice_finalize", args=[created["id"]]).json()
    assert first["xml_sha256"] == second["xml_sha256"]
    assert XRechnungInvoice.objects.filter(pk=created["id"]).count() == 1


def test_an_unissuable_draft_reports_why(client_for, accepted):
    created = create(client_for).json()   # no lines
    response = post(client_for, "api_invoice_finalize", args=[created["id"]])
    assert response.status_code == 400
    assert "line_items" in json.dumps(response.json()["detail"])


# --- who may do it ---------------------------------------------------------


def test_anonymous_requests_are_refused(db):
    assert create(Client()).status_code == 401


def test_a_user_without_the_permission_is_refused(db, django_user_model):
    user = django_user_model.objects.create_user(username="nobody", password="x")
    client = Client()
    client.force_login(user)
    assert create(client).status_code == 403


def test_finalizing_needs_its_own_permission(db, django_user_model):
    editor = api_user(django_user_model, "editor", finalize=False)
    client = Client()
    client.force_login(editor)
    created = create(client).json()
    assert post(client, "api_invoice_finalize", args=[created["id"]]).status_code == 403


def test_another_users_invoice_is_not_found(client_for, django_user_model, invoice_factory):
    hidden = invoice_factory(owner=api_user(django_user_model, "someone_else"))
    response = client_for.patch(
        reverse("django_xrechnung:api_invoice_update", args=[hidden.pk]),
        data=json.dumps({"buyer_name": "x"}),
        content_type="application/json",
    )
    # 404 rather than 403: whether it exists is itself someone else's business.
    assert response.status_code == 404


def test_csrf_is_enforced(db, django_user_model):
    """Not exempted: a logged-in session must not be a write capability for any
    page that can reach this endpoint."""
    user = api_user(django_user_model, "csrf")
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    response = client.post(
        reverse("django_xrechnung:api_invoice_create"),
        data=json.dumps(DRAFT),
        content_type="application/json",
    )
    assert response.status_code == 403


# --- the plan's "done when" ------------------------------------------------


def test_a_host_issues_for_two_sellers_through_the_api(client_for, writer, accepted):
    issued = []
    for name in ("Erste GmbH", "Zweite GmbH"):
        seller = SellerProfile.objects.create(name=name, supplier_name=name)
        # The host's API user acts for both sellers, so it belongs to both.
        SellerMembership.objects.create(seller=seller, user=writer)
        InvoiceNumberSeries.objects.create(seller=seller, code="RE", is_default=True)
        created = create(
            client_for, invoice_number="", seller=seller.pk
        ).json()
        client_for.put(
            reverse("django_xrechnung:api_invoice_lines", args=[created["id"]]),
            data=json.dumps(LINES),
            content_type="application/json",
        )
        issued.append(post(client_for, "api_invoice_finalize", args=[created["id"]]).json())

    assert [inv["status"] for inv in issued] == ["finalized", "finalized"]
    # Each seller numbers independently, so the numbers repeat.
    assert [inv["invoice_number"] for inv in issued] == ["RE-2026-0001", "RE-2026-0001"]
    assert issued[0]["seller"]["name"] != issued[1]["seller"]["name"]


def test_the_writable_field_list_names_only_real_editable_fields():
    """A typo here would silently make a field unwritable rather than erroring."""
    from django_xrechnung.api import WRITABLE_FIELDS, WRITABLE_LINE_FIELDS
    from django_xrechnung.models import XRechnungLineItem

    editable = {
        f.name for f in XRechnungInvoice._meta.get_fields() if getattr(f, "editable", False)
    } | {"output_format"}   # a form-level alias for the three format fields
    assert WRITABLE_FIELDS <= editable, WRITABLE_FIELDS - editable

    line_editable = {
        f.name for f in XRechnungLineItem._meta.get_fields() if getattr(f, "editable", False)
    } | {"supply"}  # goods or services, read only to suggest a category
    assert WRITABLE_LINE_FIELDS <= line_editable, WRITABLE_LINE_FIELDS - line_editable


def test_no_protected_field_is_writable():
    from django_xrechnung.api import WRITABLE_FIELDS

    protected = {
        "status", "xml", "pdf", "validation_report", "hybrid_report",
        "validator_version", "xml_sha256", "pdf_sha256", "report_sha256",
        "evidence", "finalized_at", "net_amount", "tax_amount", "total_amount",
        "owner", "created_at", "updated_at",
    }
    assert not (WRITABLE_FIELDS & protected), WRITABLE_FIELDS & protected


@pytest.mark.parametrize("stamp", ["2026-02-30T10:00:00+00:00", "nonsense", 12345])
def test_an_impossible_expected_updated_at_is_a_field_error(client_for, stamp):
    """Not a server error: the parser raises for well-formed impossible dates."""
    created = create(client_for).json()
    for name, method, body in (
        ("api_invoice_update", client_for.patch, {"buyer_name": "X"}),
        ("api_invoice_lines", client_for.put, LINES),
    ):
        response = method(
            reverse(f"django_xrechnung:{name}", args=[created["id"]]),
            json.dumps({**body, "expected_updated_at": stamp}),
            content_type="application/json",
        )
        assert response.status_code == 400, (name, response.content)
        assert "expected_updated_at" in response.content.decode()
