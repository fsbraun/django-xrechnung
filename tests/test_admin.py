import pytest
from django.urls import reverse
from django.utils.functional import Promise
from django.utils.translation import override

from django_xrechnung.admin import XRechnungInvoiceAdmin, XRechnungLineItemAdmin
from django_xrechnung.inbound_admin import (
    InboxAdmin,
    ReceivedDocumentAdmin,
    ValidationAttemptAdmin,
)
from django_xrechnung.models import (
    Inbox,
    ReceivedDocument,
    ValidationAttempt,
    XRechnungInvoice,
    XRechnungLineItem,
)
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


def admin_url(action, invoice=None):
    return reverse(
        f"admin:django_xrechnung_xrechnunginvoice_{action}",
        args=[invoice.pk] if invoice else [],
    )


def test_admin_model_labels_are_localized():
    models = (
        XRechnungInvoice,
        XRechnungLineItem,
        Inbox,
        ReceivedDocument,
        ValidationAttempt,
    )
    for model in models:
        assert isinstance(model._meta.verbose_name, Promise)
        assert isinstance(model._meta.verbose_name_plural, Promise)
        for field in model._meta.fields:
            if field.auto_created:
                continue
            assert isinstance(
                field.verbose_name, Promise
            ), f"{model.__name__}.{field.name} does not have a localized label"
            for _value, label in field.choices or ():
                assert isinstance(label, Promise)

    with override("de"):
        assert str(XRechnungInvoice._meta.verbose_name_plural) == "XRechnungen"
        assert (
            str(XRechnungInvoice._meta.get_field("invoice_number").verbose_name)
            == "Rechnungsnummer"
        )
        assert str(ReceivedDocument._meta.verbose_name_plural) == (
            "Empfangene Dokumente"
        )


def test_admin_forms_have_task_oriented_fieldsets():
    admin_classes = (
        XRechnungInvoiceAdmin,
        XRechnungLineItemAdmin,
        InboxAdmin,
        ReceivedDocumentAdmin,
        ValidationAttemptAdmin,
    )
    for admin_class in admin_classes:
        assert len(admin_class.fieldsets) >= 2
        assert all(
            isinstance(title, Promise) for title, _options in admin_class.fieldsets
        )

    invoice_sections = [
        str(title) for title, _options in XRechnungInvoiceAdmin.fieldsets
    ]
    assert invoice_sections[:4] == [
        "Invoice details",
        "Adjustment",
        "Supplier details",
        "Supplier address",
    ]


def test_admin_views_and_owner_filter(client, accountant, invoice, invoice_factory):
    other = invoice_factory()
    client.force_login(accountant)
    response = client.get(admin_url("changelist"))
    assert response.status_code == 200
    assert invoice.invoice_number in response.content.decode()
    assert other.invoice_number not in response.content.decode()
    assert client.get(admin_url("change", invoice)).status_code == 200
    assert client.get(admin_url("add")).status_code == 200
    response = client.get(admin_url("change", other))
    assert response.status_code in (302, 404)
    assert other.supplier_name not in response.content.decode()


def test_invoice_admin_uses_german_labels_and_fieldsets(client, accountant):
    client.force_login(accountant)
    with override("de"):
        content = client.get(admin_url("add")).content.decode()
    assert "Rechnungsdetails" in content
    assert "Rechnungsnummer" in content
    assert "Verkäuferdetails" in content
    assert "Steuer und Summen" in content


def form_data(invoice):
    data = {
        f.name: getattr(invoice, f.attname)
        for f in invoice._meta.fields
        if f.editable and not f.primary_key and getattr(invoice, f.attname) is not None
    }
    data.pop("owner", None)
    data.update(
        {
            "invoice_date": "2026-09-09",
            "service_date": "2026-09-09",
            "due_date": "2026-10-09",
            "line_items-TOTAL_FORMS": "1",
            "line_items-INITIAL_FORMS": "0",
            "line_items-MIN_NUM_FORMS": "0",
            "line_items-MAX_NUM_FORMS": "1000",
            # The instalment inline's management form, as a browser would send it.
            "instalments-TOTAL_FORMS": "0",
            "instalments-INITIAL_FORMS": "0",
            "instalments-MIN_NUM_FORMS": "0",
            "instalments-MAX_NUM_FORMS": "1000",
            "cash_discounts-TOTAL_FORMS": "0",
            "cash_discounts-INITIAL_FORMS": "0",
            "cash_discounts-MIN_NUM_FORMS": "0",
            "cash_discounts-MAX_NUM_FORMS": "1000",
            "attachments-TOTAL_FORMS": "0",
            "attachments-INITIAL_FORMS": "0",
            "attachments-MIN_NUM_FORMS": "0",
            "attachments-MAX_NUM_FORMS": "1000",
            "line_items-0-position": "1",
            "line_items-0-description": "Admin service",
            "line_items-0-quantity": "3",
            "line_items-0-unit_code": "HUR",
            "line_items-0-unit_price": "25",
            "line_items-0-tax_category": "S",
            "line_items-0-tax_rate": "19",
            "_save": "Save",
        }
    )
    return data


def test_admin_creation_with_inline_calculates_totals_and_assigns_owner(
    client, accountant, invoice
):
    client.force_login(accountant)
    data = form_data(invoice)
    data["invoice_number"] = "ADMIN-NEW"
    response = client.post(admin_url("add"), data)
    assert response.status_code == 302, (
        response.context and response.context["adminform"].form.errors
    )
    created = XRechnungInvoice.objects.get(invoice_number="ADMIN-NEW")
    assert created.owner == accountant
    assert created.net_amount == 75
    assert str(created.total_amount) == "89.25"


def test_admin_finalization_action_and_readonly_finalized_invoice(
    client, accountant, invoice, monkeypatch
):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    client.force_login(accountant)
    response = client.post(
        admin_url("changelist"),
        {"action": "finalize_selected", "_selected_action": [invoice.pk]},
    )
    assert response.status_code == 302
    invoice.refresh_from_db()
    assert invoice.status == "finalized"
    response = client.get(admin_url("change", invoice))
    assert response.status_code == 200
    assert "Download PDF" in response.content.decode()
    assert 'name="supplier_name"' not in response.content.decode()
    assert client.post(admin_url("change", invoice), {}).status_code == 403
    assert client.post(admin_url("delete", invoice), {"post": "yes"}).status_code == 403


# --- Admin actions that must refuse ---------------------------------------
#
# The changelist actions are the shortest route to finalizing or adjusting an
# invoice, so each one has to refuse for the same reasons the detail views do:
# a missing permission, an invoice the user cannot see, or a selection the
# action cannot act on.


@pytest.fixture
def viewer(db, django_user_model):
    """Staff who may look at invoices and nothing else."""
    from django.contrib.auth.models import Permission

    user = django_user_model.objects.create_user(
        username="viewer", password="test-password", is_staff=True
    )
    user.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="django_xrechnung",
            codename="view_xrechnunginvoice",
        )
    )
    return user


def run_action(client, action, invoices):
    return client.post(
        admin_url("changelist"),
        {"action": action, "_selected_action": [i.pk for i in invoices]},
        follow=True,
    )


def messages_of(response):
    return [str(m) for m in response.context["messages"]]


def test_finalize_action_refuses_without_the_finalize_permission(
    client, accountant, invoice
):
    from django.contrib import admin as django_admin
    from django.contrib.auth.models import Permission

    accountant.user_permissions.remove(
        Permission.objects.get(
            content_type__app_label="django_xrechnung",
            codename="finalize_xrechnunginvoice",
        )
    )
    accountant = type(accountant).objects.get(pk=accountant.pk)  # drop the perm cache
    client.force_login(accountant)
    run_action(client, "finalize_selected", [invoice])
    invoice.refresh_from_db()
    assert invoice.status == "draft"
    # It is not offered either, so nobody is invited to try.
    actions = XRechnungInvoiceAdmin(
        XRechnungInvoice, django_admin.site
    ).get_actions(_request_for(accountant))
    assert "finalize_selected" not in actions
    assert "adjust_selected" in actions


def test_finalize_action_reports_why_an_invoice_could_not_be_finalized(
    client, accountant, invoice, monkeypatch
):
    from django_xrechnung.validation import ValidatorUnavailable

    def unavailable(*args, **kwargs):
        raise ValidatorUnavailable("KoSIT is not installed")

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", unavailable
    )
    client.force_login(accountant)
    response = run_action(client, "finalize_selected", [invoice])
    invoice.refresh_from_db()
    assert invoice.status == "draft"
    assert any(
        invoice.invoice_number in m and "KoSIT is not installed" in m
        for m in messages_of(response)
    )


def test_finalize_action_never_reaches_another_owners_invoice(
    client, accountant, invoice_factory, monkeypatch
):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    other = invoice_factory()
    client.force_login(accountant)
    run_action(client, "finalize_selected", [other])
    other.refresh_from_db()
    assert other.status == "draft"


def test_adjust_action_needs_exactly_one_finalized_invoice(
    client, accountant, invoice, invoice_factory, monkeypatch
):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    client.force_login(accountant)
    second = invoice_factory(owner=accountant)

    # A draft cannot be adjusted.
    response = run_action(client, "adjust_selected", [invoice])
    assert "Select one finalized invoice" in " ".join(messages_of(response))

    # Neither can two invoices at once.
    response = run_action(client, "adjust_selected", [invoice, second])
    assert "Select one finalized invoice" in " ".join(messages_of(response))

    # One finalized invoice goes straight to the adjustment form.
    from django_xrechnung.services import finalize_invoice

    finalize_invoice(invoice)
    response = client.post(
        admin_url("changelist"),
        {"action": "adjust_selected", "_selected_action": [invoice.pk]},
    )
    assert response.status_code == 302
    assert response.url == reverse(
        "admin:django_xrechnung_xrechnunginvoice_adjust", args=[invoice.pk]
    )


def test_adjust_action_and_view_refuse_a_user_who_may_only_look(
    client, viewer, invoice
):
    from django.contrib import admin as django_admin

    client.force_login(viewer)
    actions = XRechnungInvoiceAdmin(
        XRechnungInvoice, django_admin.site
    ).get_actions(_request_for(viewer))
    assert "adjust_selected" not in actions
    assert "finalize_selected" not in actions
    # Deleting through the changelist is never offered, whatever the permissions.
    assert "delete_selected" not in actions
    response = client.get(
        reverse("admin:django_xrechnung_xrechnunginvoice_adjust", args=[invoice.pk])
    )
    assert response.status_code == 403


def _request_for(user):
    from django.test import RequestFactory

    request = RequestFactory().get("/admin/")
    request.user = user
    return request


def test_line_item_admin_shows_only_reachable_invoices(
    client, accountant, invoice, invoice_factory
):
    from django.contrib import admin as django_admin

    other = invoice_factory()
    line_admin = XRechnungLineItemAdmin(XRechnungLineItem, django_admin.site)
    request = _request_for(accountant)

    visible = line_admin.get_queryset(request)
    assert list(visible.values_list("invoice_id", flat=True)) == [invoice.pk]
    assert other.pk not in set(visible.values_list("invoice_id", flat=True))

    field = line_admin.formfield_for_foreignkey(
        XRechnungLineItem._meta.get_field("invoice"), request
    )
    assert list(field.queryset) == [invoice]

    # The invoice a line belongs to cannot be changed after the fact.
    assert "invoice" not in line_admin.get_readonly_fields(request)
    assert "invoice" in line_admin.get_readonly_fields(
        request, obj=invoice.line_items.first()
    )


def test_hidden_actions_still_refuse_when_invoked_directly(client, viewer, invoice):
    """get_actions() hides them; these are what refuses if that ever stops working."""
    from django.contrib import admin as django_admin
    from django.core.exceptions import PermissionDenied

    model_admin = XRechnungInvoiceAdmin(XRechnungInvoice, django_admin.site)
    request = _request_for(viewer)
    request._messages = _collect_messages(request)

    with pytest.raises(PermissionDenied):
        model_admin.adjust_selected(request, XRechnungInvoice.objects.all())

    assert model_admin.finalize_selected(request, XRechnungInvoice.objects.all()) is None
    assert "Finalize permission required." in [str(m) for m in request._messages]
    invoice.refresh_from_db()
    assert invoice.status == "draft"


def _collect_messages(request):
    from django.contrib.messages.storage.base import BaseStorage

    class Collected(BaseStorage):
        def __init__(self):
            super().__init__(request)
            self.stored = []

        def add(self, level, message, extra_tags=""):
            self.stored.append(message)

        def __iter__(self):
            return iter(self.stored)

    return Collected()


def test_download_links_offer_an_adjustment_for_a_finalized_invoice(
    client, accountant, invoice, monkeypatch
):
    from django.contrib import admin as django_admin

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    from django_xrechnung.services import finalize_invoice

    finalize_invoice(invoice)
    invoice.refresh_from_db()
    model_admin = XRechnungInvoiceAdmin(XRechnungInvoice, django_admin.site)
    model_admin.request = _request_for(accountant)
    links = model_admin.downloads(invoice)
    assert "Download PDF" in links
    assert "Create credit note or corrected invoice" in links
    assert str(invoice.pk) in links


def test_finalize_action_refuses_more_than_it_can_do_in_a_request(
    client, accountant, invoice_factory, monkeypatch
):
    """Each invoice is a validator run and a render; a browser will not wait."""
    from django_xrechnung.admin import FINALIZE_LIMIT

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    invoices = [invoice_factory(owner=accountant) for _ in range(FINALIZE_LIMIT + 1)]
    client.force_login(accountant)
    response = run_action(client, "finalize_selected", invoices)

    assert any("Select at most" in m for m in messages_of(response))
    # Refused as a whole rather than half-done: no invoice was issued.
    assert all(
        XRechnungInvoice.objects.get(pk=i.pk).status == "draft" for i in invoices
    )

    response = run_action(client, "finalize_selected", invoices[:FINALIZE_LIMIT])
    assert not any("Select at most" in m for m in messages_of(response))
    assert (
        XRechnungInvoice.objects.filter(status="finalized").count() == FINALIZE_LIMIT
    )
