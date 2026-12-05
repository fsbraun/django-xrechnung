from decimal import Decimal, localcontext

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction

from django_xrechnung.models import XRechnungInvoice, XRechnungLineItem
from django_xrechnung.services import (
    finalize_invoice,
    validate_invoice,
)
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


def test_totals_are_derived_from_lines(invoice):
    assert (invoice.net_amount, invoice.tax_amount, invoice.total_amount) == (
        Decimal("100"),
        Decimal("19"),
        Decimal("119"),
    )
    invoice.total_amount = Decimal("999")
    invoice.save()
    invoice.refresh_from_db()
    assert invoice.total_amount == Decimal("119")
    assert str(invoice).startswith("Invoice INV-")


def test_edit_and_delete_recalculate(invoice):
    line = invoice.line_items.get()
    line.quantity = Decimal("3")
    line.save()
    invoice.refresh_from_db()
    assert invoice.total_amount == Decimal("178.50")
    assert line.line_total == Decimal("150")
    invoice.line_items.all().delete()
    invoice.refresh_from_db()
    assert invoice.net_amount == invoice.tax_amount == invoice.total_amount == 0


def test_partial_line_update_uses_persisted_values(invoice):
    line = invoice.line_items.get()
    line.quantity = Decimal("3")
    line.unit_price = Decimal("999")  # Not part of this update.
    line.save(update_fields=["quantity"])
    line.refresh_from_db()
    assert line.unit_price == Decimal("50")
    assert line.line_total == Decimal("150")


def test_zero_tax_draft_has_net_total(invoice):
    line = invoice.line_items.get()
    line.tax_rate = Decimal("0")
    line.save()
    invoice.refresh_from_db()
    assert invoice.net_amount == invoice.total_amount == Decimal("100")
    with pytest.raises(ValidationError, match="Standard-rated lines carry a rate"):
        validate_invoice(invoice, list(invoice.line_items.all()))


def test_rounding_at_line_and_vat_group_level(invoice):
    line = invoice.line_items.get()
    line.quantity = Decimal("1")
    line.unit_price = Decimal("0.025")
    line.save()
    XRechnungLineItem.objects.create(
        invoice=invoice,
        position=2,
        description="Second",
        quantity=1,
        unit_price=Decimal("0.025"),
    )
    invoice.refresh_from_db()
    assert line.line_total == Decimal("0.03")
    assert invoice.net_amount == Decimal("0.06")
    assert invoice.tax_amount == Decimal(
        "0.01"
    )  # Group VAT; not two rounded line taxes.
    assert invoice.total_amount == Decimal("0.07")


@pytest.mark.parametrize(
    "field,value",
    [
        ("quantity", "0"),
        ("quantity", "-1"),
        ("unit_price", "-1"),
        ("tax_rate", "101"),
        ("unit_price", "NaN"),
    ],
)
def test_invalid_line_numbers_rejected(invoice, field, value):
    line = invoice.line_items.get()
    setattr(line, field, Decimal(value))
    with pytest.raises(ValidationError):
        line.save()


def test_overflow_rejected_without_partial_writes(invoice):
    line = invoice.line_items.get()
    line.unit_price = Decimal("999999999999")
    with pytest.raises(ValidationError):
        line.save()
    invoice.refresh_from_db()
    assert invoice.total_amount == Decimal("119")


def test_unique_invoice_number(invoice):
    with transaction.atomic(), pytest.raises(IntegrityError):
        XRechnungInvoice.objects.create(
            invoice_number=invoice.invoice_number, invoice_date=invoice.invoice_date
        )


def test_unique_line_position(invoice):
    with pytest.raises(ValidationError):
        XRechnungLineItem.objects.create(
            invoice=invoice, position=1, description="Duplicate", unit_price=1
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("buyer_reference", ""),
        ("supplier_contact_name", " "),
        ("supplier_endpoint", "not-email"),
        ("supplier_postcode", "bad"),
        ("payment_account", "DE00370400440532013000"),
        ("supplier_vat_id", "DE123"),
        ("currency", "USD"),
        ("supplier_country", "ZZ"),
        ("invoice_type", "381"),
        ("buyer_endpoint_scheme", "0001"),
    ],
)
def test_missing_or_unsupported_fields_rejected(invoice, field, value):
    setattr(invoice, field, value)
    with pytest.raises(ValidationError):
        validate_invoice(invoice, list(invoice.line_items.all()))


def test_mixed_rates_supported(invoice):
    XRechnungLineItem.objects.create(
        invoice=invoice, position=2, description="Reduced", unit_price=1, tax_rate=7
    )
    invoice.refresh_from_db()
    totals = validate_invoice(invoice, list(invoice.line_items.all()))
    assert totals.net == Decimal("101.00")
    assert totals.tax == Decimal("19.07")
    assert totals.payable == Decimal("120.07")


def test_missing_lines_and_payment_deadline_rejected(invoice):
    invoice.due_date = None
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, [])
    assert "due_date" in error.value.message_dict
    assert "line_items" in error.value.message_dict


def test_inconsistent_persisted_totals_rejected(invoice):
    # Simulate a legacy record or direct SQL write bypassing the supported API.
    models.QuerySet.update(
        XRechnungInvoice.objects.filter(pk=invoice.pk), total_amount=Decimal("999")
    )
    invoice.refresh_from_db()
    with pytest.raises(ValidationError, match="reconcile"):
        validate_invoice(invoice, list(invoice.line_items.all()))


def test_empty_draft_and_unchecked_xml(invoice):
    # The stored file, not the read-only compatibility property.
    invoice.xml = "smuggled-invoice.xml"
    with pytest.raises(ValidationError, match="artifacts"):
        invoice.save()
    with pytest.raises(ValidationError, match="artifacts"):
        XRechnungInvoice.objects.create(
            invoice_number="bad", invoice_date=invoice.invoice_date, status="finalized"
        )


def test_orm_bulk_mutations_rejected(invoice):
    for queryset in [XRechnungInvoice.objects.all(), XRechnungLineItem.objects.all()]:
        with pytest.raises(ValidationError):
            queryset.update()
        with pytest.raises(ValidationError):
            queryset.bulk_create([])
        with pytest.raises(ValidationError):
            queryset.bulk_update([], [])


def test_finalize_stores_both_artifacts_and_is_idempotent(invoice, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated",
        lambda xml, **kwargs: calls.append(xml) or accepted_validation(xml),
    )
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert finished.pdf_content.startswith(b"%PDF-")
    assert "CustomizationID" in finished.xml_content
    again = finalize_invoice(invoice)
    assert len(calls) == 1
    assert bytes(again.pdf_content) == bytes(finished.pdf_content)
    assert again.xml_content == finished.xml_content
    assert again.finalized_at == finished.finalized_at
    invoice.supplier_name = "Stale draft update"
    with pytest.raises(ValidationError, match="cannot be edited"):
        invoice.save()
    with pytest.raises(ValidationError):
        finished.delete()
    with pytest.raises(ValidationError):
        finished.line_items.get().delete()
    line = finished.line_items.get()
    line.quantity = Decimal("10")
    with pytest.raises(ValidationError):
        line.save()
    with pytest.raises(ValidationError):
        XRechnungLineItem.objects.create(
            invoice=finished, position=2, description="New", unit_price=1
        )


def test_failed_finalization_is_atomic(invoice, monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )

    def fail(*args):
        raise RuntimeError("PDF failed")

    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", fail)
    with pytest.raises(RuntimeError, match="PDF failed"):
        finalize_invoice(invoice)
    invoice.refresh_from_db()
    assert invoice.status == "draft"
    assert (
        not invoice.xml_content and not invoice.pdf_content and not invoice.finalized_at
    )


def test_validator_rejection_keeps_draft(invoice, monkeypatch):
    def reject(xml, **kwargs):
        raise ValidationError("BR-test: rejected")

    monkeypatch.setattr("django_xrechnung.validation.validate_generated", reject)
    with pytest.raises(ValidationError, match="BR-test"):
        finalize_invoice(invoice)
    invoice.refresh_from_db()
    assert invoice.status == "draft" and not invoice.pdf_content


def test_line_cannot_move_between_invoices(invoice, invoice_factory):
    line = invoice.line_items.get()
    line.invoice = invoice_factory()
    with pytest.raises(ValidationError, match="cannot be moved"):
        line.save()


def test_totals_do_not_depend_on_global_decimal_precision(invoice):
    from django_xrechnung.services import calculate_totals

    lines = list(invoice.line_items.all())
    lines[0].quantity = Decimal("123.456")
    lines[0].unit_price = Decimal("12.345678")
    expected = calculate_totals(lines)
    with localcontext() as context:
        context.prec = 5
        assert calculate_totals(lines) == expected


def test_xml_control_characters_rejected(invoice):
    invoice.supplier_name = "Invalid\x01Company"
    with pytest.raises(ValidationError, match="represented in XML"):
        validate_invoice(invoice, list(invoice.line_items.all()))


def test_service_date_and_seller_identifier_required(invoice):
    invoice.service_date = None
    invoice.supplier_vat_id = ""
    invoice.supplier_tax_id = "12/345/67890"
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, list(invoice.line_items.all()))
    assert "service_date" in error.value.message_dict
    assert "supplier_identifier" in error.value.message_dict


def test_line_items_are_scoped_through_their_invoice(invoice, django_user_model):
    from django.contrib.auth.models import Permission

    other = django_user_model.objects.create_user(username="other")
    other.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="django_xrechnung",
            codename__in=["view_xrechnunginvoice", "view_xrechnunglineitem"],
        )
    )
    owner = invoice.owner
    assert XRechnungLineItem.objects.visible_to(owner).count() == 1
    assert not XRechnungLineItem.objects.visible_to(other).exists()
    assert not XRechnungLineItem.objects.visible_to(
        django_user_model.objects.create_user(username="nobody")
    ).exists()
