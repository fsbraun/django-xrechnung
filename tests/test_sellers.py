"""Seller profiles, membership access, and inherited draft values (plan 9A.1)."""

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError

from django_xrechnung.defaults import get_seller_defaults
from django_xrechnung.models import SellerMembership, SellerProfile, XRechnungInvoice

pytestmark = pytest.mark.django_db


@pytest.fixture
def seller(db):
    return SellerProfile.objects.create(
        name="Müller & Söhne GmbH",
        supplier_name="Müller & Söhne GmbH",
        supplier_vat_id="DE123456789",
        supplier_street="Musterstraße 1",
        supplier_postcode="10115",
        supplier_city="Berlin",
        supplier_contact_name="Erika Müller",
        supplier_contact_phone="+49 30 1234567",
        supplier_contact_email="rechnung@example.org",
        supplier_endpoint="rechnung@example.org",
        payment_account="DE89370400440532013000",
        payment_account_name="Müller & Söhne GmbH",
    )


@pytest.fixture
def other_seller(db):
    return SellerProfile.objects.create(
        name="Zweite Firma GmbH", supplier_name="Zweite Firma GmbH"
    )


def viewer(django_user_model, username):
    """A user who may view invoices but has no manage-all permission."""
    user = django_user_model.objects.create_user(username=username, password="x")
    user.user_permissions.add(
        Permission.objects.get(codename="view_xrechnunginvoice")
    )
    return django_user_model.objects.get(pk=user.pk)


# --- draft values ----------------------------------------------------------


def test_profile_supplies_draft_defaults(seller):
    defaults = get_seller_defaults(seller)
    assert defaults["supplier_name"] == "Müller & Söhne GmbH"
    assert defaults["payment_account"] == "DE89370400440532013000"
    assert defaults["supplier_country"] == "DE"


def test_profile_wins_over_the_setting(seller, settings):
    settings.DJANGO_XRECHNUNG = {
        **getattr(settings, "DJANGO_XRECHNUNG", {}),
        "SELLER_DEFAULTS": {"supplier_name": "Aus den Einstellungen"},
    }
    assert get_seller_defaults(seller)["supplier_name"] == "Müller & Söhne GmbH"
    # Without a profile the setting is still what a single-seller install gets.
    assert get_seller_defaults()["supplier_name"] == "Aus den Einstellungen"


def test_defaults_cannot_write_back_to_the_profile(seller):
    defaults = get_seller_defaults(seller)
    defaults["supplier_name"] = "Geändert"
    seller.refresh_from_db()
    assert seller.supplier_name == "Müller & Söhne GmbH"


def test_finalized_invoice_does_not_follow_a_later_profile_edit(invoice, seller, monkeypatch):
    """The whole point of copying: correcting a profile cannot rewrite history."""
    from django_xrechnung.services import finalize_invoice
    from tests.validation_helpers import accepted_validation

    invoice.seller = seller
    invoice.save()
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    seller.supplier_name = "Ganz anderer Name"
    seller.save()
    invoice.refresh_from_db()
    assert invoice.supplier_name == "Müller & Söhne GmbH"
    # The stored XML keeps the name it was issued with, ampersand escaped as XML.
    assert "Müller &amp; Söhne GmbH" in invoice.xml_content
    assert "Ganz anderer Name" not in invoice.xml_content


# --- access ----------------------------------------------------------------


def test_membership_grants_access_without_ownership(
    invoice_factory, seller, django_user_model
):
    colleague = viewer(django_user_model, "colleague")
    owner = viewer(django_user_model, "owner")
    invoice = invoice_factory(owner=owner, seller=seller)
    assert invoice not in XRechnungInvoice.objects.visible_to(colleague)
    SellerMembership.objects.create(seller=seller, user=colleague)
    colleague = django_user_model.objects.get(pk=colleague.pk)
    assert invoice in XRechnungInvoice.objects.visible_to(colleague)


def test_membership_does_not_leak_across_sellers(
    invoice_factory, seller, other_seller, django_user_model
):
    colleague = viewer(django_user_model, "colleague")
    SellerMembership.objects.create(seller=other_seller, user=colleague)
    colleague = django_user_model.objects.get(pk=colleague.pk)
    invoice = invoice_factory(owner=None, seller=seller)
    assert invoice not in XRechnungInvoice.objects.visible_to(colleague)


def test_ownership_still_grants_access_without_a_seller(
    invoice_factory, django_user_model
):
    """Invoices predating seller profiles have no seller and must stay reachable."""
    owner = viewer(django_user_model, "owner")
    invoice = invoice_factory(owner=owner)
    assert invoice.seller is None
    assert invoice in XRechnungInvoice.objects.visible_to(owner)


def test_each_invoice_appears_once_for_a_member_who_also_owns_it(
    invoice_factory, seller, django_user_model
):
    """Owner OR membership is an either/or, not a reason to return a row twice."""
    user = viewer(django_user_model, "both")
    SellerMembership.objects.create(seller=seller, user=user)
    user = django_user_model.objects.get(pk=user.pk)
    invoice_factory(owner=user, seller=seller)
    assert XRechnungInvoice.objects.visible_to(user).count() == 1


def test_seller_profiles_are_scoped_to_their_members(
    seller, other_seller, django_user_model
):
    user = viewer(django_user_model, "member")
    SellerMembership.objects.create(seller=seller, user=user)
    user = django_user_model.objects.get(pk=user.pk)
    visible = SellerProfile.objects.visible_to(user)
    assert list(visible) == [seller]


# --- integrity -------------------------------------------------------------


def test_a_seller_with_invoices_cannot_be_deleted(invoice_factory, seller):
    from django.db.models import ProtectedError

    invoice_factory(seller=seller)
    with pytest.raises(ProtectedError):
        seller.delete()


def test_membership_is_unique_per_user_and_seller(seller, django_user_model):
    from django.db.utils import IntegrityError

    user = viewer(django_user_model, "dup")
    SellerMembership.objects.create(seller=seller, user=user)
    with pytest.raises(IntegrityError):
        SellerMembership.objects.create(seller=seller, user=user)


def test_inbox_can_be_mapped_to_a_seller(seller, django_user_model):
    from django_xrechnung.models import Inbox

    owner = viewer(django_user_model, "inboxowner")
    inbox = Inbox.objects.create(name="Eingang", owner=owner, seller=seller)
    assert inbox.seller == seller
    assert list(seller.inboxes.all()) == [inbox]


def test_adjustment_keeps_the_seller_of_the_invoice_it_corrects(
    invoice, seller, monkeypatch
):
    from django_xrechnung.services import create_adjustment, finalize_invoice
    from tests.validation_helpers import accepted_validation

    invoice.seller = seller
    invoice.save()
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    credit = create_adjustment(
        invoice,
        invoice_number="CN-SELLER",
        invoice_date=invoice.invoice_date,
        invoice_type="381",
        adjustment_reason="Storno",
    )
    assert credit.seller_id == seller.pk


def test_admin_offers_only_sellers_the_user_may_act_for(
    seller, other_seller, django_user_model, rf
):
    from django.contrib.admin.sites import AdminSite

    from django_xrechnung.admin import XRechnungInvoiceAdmin

    user = viewer(django_user_model, "scoped")
    SellerMembership.objects.create(seller=seller, user=user)
    user = django_user_model.objects.get(pk=user.pk)
    request = rf.get("/")
    request.user = user
    admin_instance = XRechnungInvoiceAdmin(XRechnungInvoice, AdminSite())
    field = admin_instance.formfield_for_foreignkey(
        XRechnungInvoice._meta.get_field("seller"), request
    )
    assert list(field.queryset) == [seller]


def test_admin_does_not_offer_an_inactive_seller(seller, django_user_model, rf):
    from django.contrib.admin.sites import AdminSite

    from django_xrechnung.admin import XRechnungInvoiceAdmin

    user = viewer(django_user_model, "inactive")
    SellerMembership.objects.create(seller=seller, user=user)
    seller.is_active = False
    seller.save()
    user = django_user_model.objects.get(pk=user.pk)
    request = rf.get("/")
    request.user = user
    admin_instance = XRechnungInvoiceAdmin(XRechnungInvoice, AdminSite())
    field = admin_instance.formfield_for_foreignkey(
        XRechnungInvoice._meta.get_field("seller"), request
    )
    assert list(field.queryset) == []


# --- mapping existing records ----------------------------------------------


def test_a_finalized_invoice_cannot_be_mapped_by_saving_it(invoice, seller, monkeypatch):
    """Why django_xrechnung.sellers exists: save() refuses a finalized invoice."""
    from django_xrechnung.services import finalize_invoice
    from tests.validation_helpers import accepted_validation

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    invoice.seller = seller
    with pytest.raises(ValidationError):
        invoice.save()


def test_assign_seller_maps_a_finalized_invoice_without_touching_it(
    invoice, seller, monkeypatch
):
    from django_xrechnung.sellers import assign_seller
    from django_xrechnung.services import finalize_invoice
    from tests.validation_helpers import accepted_validation

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    before = (invoice.xml_sha256, invoice.xml_content, invoice.finalized_at)

    assign_seller(invoice, seller)

    invoice.refresh_from_db()
    assert invoice.seller_id == seller.pk
    assert invoice.status == "finalized"
    # The document, its hash and its issuance time are untouched.
    assert (invoice.xml_sha256, invoice.xml_content, invoice.finalized_at) == before


def test_assign_seller_refuses_an_inactive_seller(invoice, seller):
    from django_xrechnung.sellers import assign_seller

    seller.is_active = False
    seller.save()
    with pytest.raises(ValidationError):
        assign_seller(invoice, seller)


def test_bulk_mapping_claims_only_unmapped_invoices(
    invoice_factory, seller, other_seller
):
    from django_xrechnung.sellers import assign_seller_to_unmapped

    already = invoice_factory(seller=other_seller)
    unmapped = invoice_factory()
    count = assign_seller_to_unmapped(seller)
    assert count == 1
    already.refresh_from_db()
    unmapped.refresh_from_db()
    assert already.seller_id == other_seller.pk
    assert unmapped.seller_id == seller.pk


def test_assign_seller_rejects_something_that_is_not_a_profile(invoice):
    from django_xrechnung.sellers import assign_seller

    with pytest.raises(ValidationError):
        assign_seller(invoice, "Müller & Söhne GmbH")


def test_assign_seller_accepts_none_to_unmap(invoice, seller):
    from django_xrechnung.sellers import assign_seller

    assign_seller(invoice, seller)
    assign_seller(invoice, None)
    invoice.refresh_from_db()
    assert invoice.seller_id is None


def test_assign_seller_reports_an_invoice_that_is_gone(invoice, seller):
    from django_xrechnung.models import XRechnungInvoice
    from django_xrechnung.sellers import assign_seller

    stale = XRechnungInvoice.objects.get(pk=invoice.pk)
    invoice.delete()
    with pytest.raises(ValidationError):
        assign_seller(stale, seller)


def test_bulk_mapping_rejects_a_non_profile_and_an_inactive_seller(seller):
    from django_xrechnung.sellers import assign_seller_to_unmapped

    with pytest.raises(ValidationError):
        assign_seller_to_unmapped("not a profile")
    seller.is_active = False
    seller.save()
    with pytest.raises(ValidationError):
        assign_seller_to_unmapped(seller)


def test_bulk_mapping_accepts_a_narrowed_queryset(invoice_factory, seller):
    from django_xrechnung.models import XRechnungInvoice
    from django_xrechnung.sellers import assign_seller_to_unmapped

    wanted = invoice_factory(supplier_name="Müller & Söhne GmbH")
    skipped = invoice_factory(supplier_name="Jemand anderes")
    count = assign_seller_to_unmapped(
        seller,
        queryset=XRechnungInvoice.objects.filter(supplier_name="Müller & Söhne GmbH"),
    )
    assert count == 1
    wanted.refresh_from_db()
    skipped.refresh_from_db()
    assert wanted.seller_id == seller.pk and skipped.seller_id is None


def test_profiles_are_hidden_from_anonymous_and_inactive_users(seller, django_user_model):
    from django.contrib.auth.models import AnonymousUser

    from django_xrechnung.models import SellerProfile

    assert not SellerProfile.objects.visible_to(AnonymousUser()).exists()
    user = viewer(django_user_model, "deactivated")
    SellerMembership.objects.create(seller=seller, user=user)
    user.is_active = False
    user.save()
    assert not SellerProfile.objects.visible_to(user).exists()


def test_seller_models_have_readable_labels(seller, django_user_model):
    user = viewer(django_user_model, "labelled")
    membership = SellerMembership.objects.create(seller=seller, user=user)
    assert str(seller) == "Müller & Söhne GmbH"
    assert "Müller & Söhne GmbH" in str(membership)


def test_manage_all_sees_every_seller_without_membership(
    seller, other_seller, django_user_model
):
    user = viewer(django_user_model, "manager")
    user.user_permissions.add(
        Permission.objects.get(codename="manage_all_invoices")
    )
    user = django_user_model.objects.get(pk=user.pk)
    visible = SellerProfile.objects.visible_to(user)
    assert set(visible) == {seller, other_seller}
