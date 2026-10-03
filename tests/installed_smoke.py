"""Run with a wheel installed in a fresh venv and cwd outside the checkout."""

import os
import sys
from datetime import date
from pathlib import Path

import django
from django.conf import settings

settings.configure(
    SECRET_KEY="installed-package-smoke-test",
    INSTALLED_APPS=[
        "django.contrib.auth",
        "django.contrib.contenttypes",
        "django.contrib.sessions",
        "django_xrechnung",
    ],
    DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
    ROOT_URLCONF=__name__,
    TEMPLATES=[
        {"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}
    ],
    MIDDLEWARE=[
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
    ],
    ALLOWED_HOSTS=["testserver"],
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
    DJANGO_XRECHNUNG={
        "KOSIT_HOME": os.environ["KOSIT_HOME"],
        "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
        "VALIDATOR_TIMEOUT": int(os.environ.get("XRECHNUNG_TEST_VALIDATOR_TIMEOUT", "60")),
        "INBOUND_LIMITS": {"seconds": int(os.environ.get("XRECHNUNG_TEST_VALIDATOR_TIMEOUT", "60"))},
        "SELLER_DEFAULTS": {
            "supplier_name": "Test GmbH",
            "payment_account": "DE89370400440532013000",
        },
    },
)
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.db import connection  # noqa: E402
from django.db.migrations.loader import MigrationLoader  # noqa: E402
from django.db.migrations.recorder import MigrationRecorder  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import include, path  # noqa: E402

import django_xrechnung  # noqa: E402
from django_xrechnung.artifacts import read_artifact  # noqa: E402
from django_xrechnung.inbound import create_inbox, ingest_document  # noqa: E402
from django_xrechnung.models import XRechnungLineItem  # noqa: E402
from django_xrechnung.services import (  # noqa: E402
    create_adjustment,
    create_draft,
    finalize_invoice,
)

urlpatterns = [path("xrechnung/", include("django_xrechnung.urls"))]
assert Path(django_xrechnung.__file__).is_relative_to(Path(sys.prefix))
call_command("migrate", verbosity=0)
# Every migration the wheel ships must be present and applied. Asserting the set
# rather than one filename catches a migration missing from the wheel without
# breaking whenever migrations are renumbered.
shipped = {
    name
    for app_label, name in MigrationLoader(connection).disk_migrations
    if app_label == "django_xrechnung"
}
applied = set(
    MigrationRecorder.Migration.objects.filter(app="django_xrechnung").values_list(
        "name", flat=True
    )
)
assert len(shipped) >= 9, shipped
assert not shipped - applied, shipped - applied
user = get_user_model().objects.create_superuser(
    "smoke", "smoke@example.org", "test-password"
)
invoice = create_draft(
    {
        "owner": user,
        "invoice_number": "INSTALLED-001",
        "invoice_date": date(2026, 9, 9),
        "service_date": date(2026, 9, 9),
        "due_date": date(2026, 10, 9),
        "supplier_vat_id": "DE123456789",
        "supplier_street": "Teststraße 1",
        "supplier_postcode": "10115",
        "supplier_city": "Berlin",
        "supplier_contact_name": "Erika Müller",
        "supplier_contact_phone": "+49 30 1234567",
        "supplier_contact_email": "test@example.org",
        "supplier_endpoint": "test@example.org",
        "buyer_name": "Verwaltung",
        "buyer_street": "Rathausstraße 2",
        "buyer_postcode": "28195",
        "buyer_city": "Bremen",
        "buyer_endpoint": "buyer@example.org",
        "buyer_reference": "04011000-12345-03",
    }
)
XRechnungLineItem.objects.create(
    invoice=invoice, position=1, description="Dienstleistung", unit_price=100
)
XRechnungLineItem.objects.create(
    invoice=invoice, position=2, description="Ware", unit_price=50, tax_rate=7
)
for position, category in [(3, "E"), (4, "AE")]:
    XRechnungLineItem.objects.create(
        invoice=invoice, position=position, description=f"{category} Leistung",
        unit_price=100, tax_category=category, tax_rate=0,
    )
invoice.tax_exemption_reason = "Steuerfreie Leistung: Befreiungsgrund im Test"
invoice.buyer_vat_id = "DE987654321"
invoice.save()
invoice = finalize_invoice(invoice)
assert invoice.supplier_name == "Test GmbH"
assert str(invoice.total_amount) == "372.50"
def downloaded(response):
    """Downloads stream from storage, so the body is not on ``.content``."""
    assert response.status_code == 200, response.status_code
    return b"".join(response.streaming_content)


client = Client()
client.force_login(user)
assert client.get(f"/xrechnung/invoice/{invoice.pk}/").status_code == 200
assert (
    downloaded(client.get(f"/xrechnung/api/invoices/{invoice.pk}/xml/"))
    == invoice.xml_content.encode()
)
assert (
    downloaded(client.get(f"/xrechnung/api/invoices/{invoice.pk}/pdf/"))
    == invoice.pdf_content
)
for kind in ("381", "384"):
    draft = create_adjustment(
        invoice,
        invoice_number=f"INSTALLED-{kind}",
        invoice_date=date(2026, 9, 10),
        invoice_type=kind,
        adjustment_reason="Installed package adjustment",
    )
    draft.payment_account = "DE02120300000000202051"
    draft.payment_account_name = "Refund recipient"
    draft.due_date = date(2026, 10, 10)
    draft.save()
    finished = finalize_invoice(draft)
    assert finished.preceding_invoice == invoice
    assert str(finished.total_amount) == "372.50"
    assert (
        downloaded(client.get(f"/xrechnung/api/invoices/{finished.pk}/xml/"))
        == finished.xml_content.encode()
    )
    assert (
        downloaded(client.get(f"/xrechnung/api/invoices/{finished.pk}/pdf/"))
        == finished.pdf_content
    )
inbox = create_inbox(user=user, name="Installed receipt test")
receipt, created = ingest_document(inbox.pk, invoice.xml_content.encode(), user=user)
assert created and receipt.latest_attempt.validation_state == "accepted"
assert read_artifact(receipt.original) == invoice.xml_content.encode()
repeated, created = ingest_document(inbox.pk, invoice.xml_content.encode(), user=user)
assert not created and repeated.pk == receipt.pk and repeated.attempts.count() == 1
print(
    "Installed wheel: migrations, defaults, mixed VAT, exemptions, reverse charge, credits, corrections, KoSIT, XML/PDF downloads and immutable receipt ingestion passed."
)
