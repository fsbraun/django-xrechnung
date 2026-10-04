from datetime import date

import pytest
from django.core.exceptions import ImproperlyConfigured

from django_xrechnung.defaults import get_seller_defaults
from django_xrechnung.models import XRechnungInvoice
from django_xrechnung.services import create_draft, create_invoice, finalize_invoice
from tests.validation_helpers import accepted_validation

from .test_admin import admin_url, form_data

pytestmark = pytest.mark.django_db


@pytest.fixture
def seller_defaults(settings):
    defaults = {
        "supplier_name": "Default Seller GmbH",
        "supplier_street": "Musterstraße 1",
        "supplier_city": "Berlin",
        "supplier_postcode": "10115",
        "supplier_vat_id": "DE123456789",
        "supplier_contact_name": "Erika Müller",
        "supplier_contact_phone": "+49 30 1234567",
        "supplier_contact_email": "default@example.org",
        "supplier_endpoint": "default@example.org",
        "payment_account": "DE89370400440532013000",
        "payment_account_name": "Default Seller GmbH",
        "payment_terms": "Zahlbar innerhalb von 30 Tagen.",
    }
    settings.DJANGO_XRECHNUNG = {"SELLER_DEFAULTS": defaults}
    return defaults


def test_admin_prefills_new_invoices_only(client, accountant, invoice, seller_defaults):
    client.force_login(accountant)
    form = client.get(admin_url("add")).context["adminform"].form
    for field, value in seller_defaults.items():
        assert form[field].value() == value
    form = client.get(admin_url("change", invoice)).context["adminform"].form
    assert form["supplier_name"].value() == invoice.supplier_name
    assert form["supplier_endpoint"].value() == invoice.supplier_endpoint
    # A caller can explicitly override an initial value as with normal Django admin.
    form = (
        client.get(admin_url("add"), {"supplier_name": "Another Seller"})
        .context["adminform"]
        .form
    )
    assert form["supplier_name"].value() == "Another Seller"


def test_admin_submission_preserves_edits_and_blank_values(
    client, accountant, invoice, seller_defaults
):
    client.force_login(accountant)
    data = form_data(invoice)
    data.update(seller_defaults)
    data.update(
        invoice_number="DEFAULTS-ADMIN", supplier_name="Edited Seller", payment_terms=""
    )
    response = client.post(admin_url("add"), data)
    assert response.status_code == 302
    created = XRechnungInvoice.objects.get(invoice_number="DEFAULTS-ADMIN")
    assert created.supplier_name == "Edited Seller"
    assert created.payment_terms == ""
    assert created.supplier_endpoint == seller_defaults["supplier_endpoint"]
    assert created.owner == accountant
    # Redisplay an invalid form without restoring defaults. A blank invoice
    # number no longer makes it invalid -- that asks for automatic numbering --
    # so an unparseable date stands in.
    data["invoice_date"] = "not-a-date"
    response = client.post(admin_url("add"), data)
    assert response.status_code == 200
    form = response.context["adminform"].form
    assert form["supplier_name"].value() == "Edited Seller"
    assert form["payment_terms"].value() == ""


def test_creation_copies_defaults_and_explicit_values_win(accountant, seller_defaults):
    invoice = create_draft(
        {
            "owner": accountant,
            "invoice_number": "DEFAULTS-PYTHON",
            "invoice_date": date(2026, 9, 9),
            "supplier_name": "Override",
            "supplier_vat_id": "",
            "buyer_name": "Buyer",
        }
    )
    assert invoice.supplier_name == "Override"
    assert invoice.supplier_vat_id == ""
    assert invoice.supplier_city == "Berlin"
    assert invoice.payment_account == seller_defaults["payment_account"]
    assert invoice.owner == accountant
    assert invoice.status == "draft"
    seller_defaults["supplier_city"] = "Bremen"
    invoice.save()
    invoice.refresh_from_db()
    assert invoice.supplier_city == "Berlin"
    another = create_draft(
        {
            "invoice_number": "DEFAULTS-NEXT",
            "invoice_date": date(2026, 9, 9),
            "buyer_name": "Buyer",
        }
    )
    assert another.supplier_city == "Bremen"
    assert another.owner_id is None
    copy = get_seller_defaults()
    copy["supplier_city"] = "Hamburg"
    assert get_seller_defaults()["supplier_city"] == "Bremen"


def test_finalized_documents_do_not_change_with_defaults(
    invoice, seller_defaults, monkeypatch
):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finished = finalize_invoice(invoice)
    seller_defaults["supplier_name"] = "Changed Seller"
    seller_defaults["payment_account"] = "DE12500105170648489890"
    again = finalize_invoice(invoice)
    assert again.supplier_name == invoice.supplier_name
    assert again.xml_content == finished.xml_content
    assert bytes(again.pdf_content) == bytes(finished.pdf_content)


def test_defaults_from_pyproject_with_django_override(settings, tmp_path):
    settings.BASE_DIR = tmp_path
    (tmp_path / "pyproject.toml").write_text(
        '[tool.django-xrechnung.SELLER_DEFAULTS]\nsupplier_name = "TOML Seller"\nsupplier_city = "Berlin"\n'
    )
    settings.DJANGO_XRECHNUNG = {}
    assert get_seller_defaults()["supplier_name"] == "TOML Seller"
    settings.DJANGO_XRECHNUNG = {"SELLER_DEFAULTS": {"supplier_name": "Django Seller"}}
    assert get_seller_defaults() == {"supplier_name": "Django Seller"}


@pytest.mark.parametrize(
    "defaults",
    [
        None,
        [],
        {"owner": "1"},
        {"status": "finalized"},
        {"buyer_name": "Buyer"},
        {"xml_content": "<Invoice/>"},
        {"supplier_name": 42},
        {"supplier_endpoint": "not-email"},
        {"supplier_country": "FR"},
        {"supplier_name": "x" * 201},
    ],
)
def test_invalid_defaults_fail_clearly(settings, defaults):
    settings.DJANGO_XRECHNUNG = {"SELLER_DEFAULTS": defaults}
    with pytest.raises(ImproperlyConfigured, match="SELLER_DEFAULTS"):
        get_seller_defaults()


def test_no_defaults_preserves_model_creation_behavior(settings):
    settings.DJANGO_XRECHNUNG = {}
    assert get_seller_defaults() == {}
    invoice = create_draft(
        {
            "invoice_number": "NO-DEFAULTS",
            "invoice_date": date(2026, 9, 9),
            "supplier_name": "Explicit Seller",
            "buyer_name": "Buyer",
        }
    )
    assert invoice.supplier_name == "Explicit Seller"
    assert invoice.currency == "EUR"


# One rule for every way of creating a draft


def profile(name, city, **extra):
    from django_xrechnung.models import SellerProfile

    return SellerProfile.objects.create(
        name=name, supplier_name=f"{name} GmbH", supplier_city=city, **extra
    )


def test_a_named_seller_supplies_its_own_defaults_not_the_settings(seller_defaults):
    seller = profile("Nord", "Hamburg")
    for reference in (seller, seller.pk):
        invoice = create_draft(
            {"seller": reference, "invoice_number": f"S-{reference!s:.8}",
             "invoice_date": date(2026, 9, 9), "buyer_name": "Buyer"}
        )
        assert (invoice.supplier_name, invoice.supplier_city) == ("Nord GmbH", "Hamburg")
        # The profile leaves these empty, and the setting is not mixed in.
        assert invoice.payment_terms == ""


def test_profile_changes_never_reach_existing_drafts(seller_defaults):
    seller = profile("Nord", "Hamburg")
    invoice = create_draft(
        {"seller": seller, "invoice_number": "S-1",
         "invoice_date": date(2026, 9, 9), "buyer_name": "Buyer"}
    )
    seller.supplier_city = "Kiel"
    seller.save()
    invoice.refresh_from_db()
    assert invoice.supplier_city == "Hamburg"


def test_every_way_of_creating_a_draft_starts_from_the_same_defaults(
    client, accountant, seller_defaults
):
    """Admin, Python and the JSON API: one seller, one set of defaults."""
    import json

    from django.urls import reverse

    from django_xrechnung.models import SellerMembership

    seller = profile("Nord", "Hamburg", payment_terms="14 Tage netto")
    SellerMembership.objects.create(seller=seller, user=accountant)
    client.force_login(accountant)
    fields = ("supplier_name", "supplier_city", "payment_terms", "supplier_street")

    # The admin prefills from the only seller this user may issue for.
    form = client.get(admin_url("add")).context["adminform"].form
    admin = {field: form[field].value() or "" for field in fields}

    python = create_draft(
        {"seller": seller, "invoice_number": "PY-1",
         "invoice_date": date(2026, 9, 9), "buyer_name": "Buyer"}
    )
    response = client.post(
        reverse("django_xrechnung:api_invoice_create"),
        json.dumps({"seller": seller.pk, "invoice_number": "API-1",
                    "invoice_date": "2026-09-09", "buyer_name": "Buyer"}),
        content_type="application/json",
    )
    assert response.status_code == 201, response.content
    api = XRechnungInvoice.objects.get(invoice_number="API-1")

    expected = {field: getattr(seller, field) for field in fields}
    assert admin == expected
    assert {field: getattr(python, field) for field in fields} == expected
    assert {field: getattr(api, field) for field in fields} == expected


def test_without_a_seller_every_way_uses_the_setting(client, accountant, seller_defaults):
    import json

    from django.urls import reverse

    client.force_login(accountant)
    response = client.post(
        reverse("django_xrechnung:api_invoice_create"),
        json.dumps({"invoice_number": "API-1", "invoice_date": "2026-09-09",
                    "buyer_name": "Buyer", "payment_terms": ""}),
        content_type="application/json",
    )
    assert response.status_code == 201, response.content
    api = XRechnungInvoice.objects.get(invoice_number="API-1")
    assert api.supplier_name == seller_defaults["supplier_name"]
    # Explicit values win over defaults, blank ones included.
    assert api.payment_terms == ""


def test_create_invoice_is_deprecated_and_keeps_its_old_behaviour(seller_defaults):
    seller = profile("Nord", "Hamburg")
    with pytest.warns(DeprecationWarning, match="create_draft"):
        invoice = create_invoice(
            seller=seller, invoice_number="OLD-1", invoice_date=date(2026, 9, 9)
        )
    # As before: the setting's defaults, even though a seller is named.
    assert invoice.supplier_name == seller_defaults["supplier_name"]
