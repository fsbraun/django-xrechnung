from datetime import date
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model

from django_xrechnung.models import XRechnungInvoice, XRechnungLineItem
from django_xrechnung.services import finalize_invoice

user = get_user_model().objects.filter(is_superuser=True).first()
if user is None:
    raise RuntimeError("Create a development superuser before running this example.")

invoice = XRechnungInvoice.objects.create(
    owner=user,
    invoice_number="INV-DEMO-001",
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
assert invoice.total_amount == Decimal("226.00")
Path("INV-DEMO-001.xml").write_text(invoice.xml_content, encoding="utf-8")
Path("INV-DEMO-001.pdf").write_bytes(bytes(invoice.pdf_content))
print(invoice.status, invoice.total_amount)
