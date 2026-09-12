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
