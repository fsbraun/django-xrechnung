"""Fictional invoice shared by the runnable example and the tutorial."""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from django_xrechnung.models import XRechnungInvoice, XRechnungLineItem
from django_xrechnung.services import finalize_invoice


def create_demo_invoice(owner, invoice_number="INV-DEMO-001"):
    """Create and finalize one demo invoice atomically; duplicate numbers fail.

    This demo requires an existing active superuser. It does not create accounts,
    choose real tax treatments, apply seller defaults, or modify existing invoices.
    """
    if owner is None or not owner.pk or not owner.is_active or not owner.is_superuser:
        raise ValidationError("An existing active superuser is required for this demo.")
    with transaction.atomic():
        invoice = XRechnungInvoice.objects.create(
            owner=owner,
            invoice_number=invoice_number,
            invoice_date=date(2026, 9, 9),
            service_date=date(2026, 9, 9),
            due_date=date(2026, 10, 9),
            buyer_reference="04011000-12345-03",
            supplier_name="Müller & Söhne GmbH",
            supplier_vat_id="DE123456789",
            supplier_street="Musterstraße 1",
            supplier_postcode="10115",
            supplier_city="Berlin",
            supplier_contact_name="Erika Müller",
            supplier_contact_phone="+49 30 1234567",
            supplier_contact_email="rechnung@example.org",
            supplier_endpoint="rechnung@example.org",
            buyer_name="Beispielverwaltung",
            buyer_street="Rathausstraße 2",
            buyer_postcode="28195",
            buyer_city="Bremen",
            buyer_endpoint="eingang@example.org",
            payment_account="DE89370400440532013000",
            payment_account_name="Müller & Söhne GmbH",
        )
        XRechnungLineItem.objects.create(
            invoice=invoice,
            position=1,
            description="Beratung & Prüfung",
            quantity=Decimal("2.000"),
            unit_code="HUR",
            unit_price=Decimal("50.000000"),
            tax_rate=Decimal("19.00"),
        )

        XRechnungLineItem.objects.create(
            invoice=invoice,
            position=2,
            description="Demonstration: reduced-rate item",
            quantity=Decimal("1.000"),
            unit_code="C62",
            unit_price=Decimal("100.000000"),
            tax_rate=Decimal("7.00"),
        )

        invoice = finalize_invoice(invoice)
        return invoice
