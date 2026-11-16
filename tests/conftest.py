from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission

from django_xrechnung.models import XRechnungInvoice, XRechnungLineItem


@pytest.fixture(autouse=True)
def artifact_media(settings, tmp_path_factory, worker_id):
    """Every test writes its documents into its own directory.

    Artifacts are files, so without this they accumulate wherever the tests were
    started from, and one test could read what another one wrote.
    """
    settings.MEDIA_ROOT = str(
        tmp_path_factory.mktemp(f"media-{worker_id}", numbered=True)
    )
    return settings.MEDIA_ROOT


@pytest.fixture
def accountant(db, django_user_model):
    user = django_user_model.objects.create_user(
        username="accountant", password="test-password", is_staff=True
    )
    user.user_permissions.add(
        *Permission.objects.filter(content_type__app_label="django_xrechnung").exclude(
            codename="manage_all_invoices"
        )
    )
    return user


@pytest.fixture
def invoice_factory(db):
    def create(**overrides):
        values = {
            "invoice_number": f"INV-{XRechnungInvoice.objects.count() + 1:04}",
            "invoice_date": date(2026, 9, 9),
            "service_date": date(2026, 9, 9),
            "due_date": date(2026, 10, 9),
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
            "payment_account_name": "Müller & Söhne GmbH",
        }
        values.update(overrides)
        invoice = XRechnungInvoice.objects.create(**values)
        XRechnungLineItem.objects.create(
            invoice=invoice,
            position=1,
            description="Beratung & Prüfung <Projekt>",
            quantity=Decimal("2.000"),
            unit_price=Decimal("50.000000"),
            unit_code="HUR",
        )
        invoice.refresh_from_db()
        return invoice

    return create


@pytest.fixture
def invoice(invoice_factory, accountant):
    return invoice_factory(owner=accountant)


def pytest_addoption(parser):
    parser.addoption(
        "--require-hybrid",
        action="store_true",
        help="Require veraPDF and real hybrid checks",
    )
    parser.addoption(
        "--require-saxon",
        action="store_true",
        help="Fail instead of skipping when the Java-free backend cannot run",
    )
    parser.addoption(
        "--require-kosit",
        action="store_true",
        help="Fail instead of skipping when KoSIT is not configured",
    )


def pytest_collection_modifyitems(config, items):
    import os

    from django.conf import settings

    # Concurrency tests need independent connections and real row locking.
    if settings.DATABASES["default"]["ENGINE"] != "django.db.backends.postgresql":
        for item in items:
            if "concurrency" in item.keywords:
                item.add_marker(
                    pytest.mark.skip(
                        reason="Set XRECHNUNG_TEST_DB=postgres to run concurrency tests"
                    )
                )

    if not os.environ.get("VERAPDF_JAR"):
        if config.getoption("--require-hybrid"):
            raise pytest.UsageError(
                "VERAPDF_JAR is required for hybrid validation tests"
            )
        for item in items:
            if "hybrid" in item.keywords:
                item.add_marker(
                    pytest.mark.skip(
                        reason="Set VERAPDF_JAR to run PDF/A conformance checks"
                    )
                )
    from importlib.util import find_spec

    if not (os.environ.get("KOSIT_HOME") and find_spec("saxonche")):
        if config.getoption("--require-saxon"):
            raise pytest.UsageError(
                "KOSIT_HOME and saxonche are required for Java-free validation tests"
            )
        for item in items:
            if "saxon" in item.keywords:
                item.add_marker(
                    pytest.mark.skip(
                        reason="Set KOSIT_HOME and install saxonche to run "
                        "Java-free validation"
                    )
                )
    if config.getoption("--require-hybrid") and not os.environ.get("KOSIT_HOME"):
        raise pytest.UsageError("KOSIT_HOME is required for hybrid XML validation")
    if os.environ.get("KOSIT_HOME"):
        return
    if config.getoption("--require-kosit"):
        raise pytest.UsageError("KOSIT_HOME is required for official validation tests")
    for item in items:
        if "kosit" in item.keywords:
            item.add_marker(
                pytest.mark.skip(
                    reason="Set KOSIT_HOME and JAVA_BIN to run official validation"
                )
            )


@pytest.fixture
def mixed_invoice(invoice):
    for position in (2, 3):
        XRechnungLineItem.objects.create(
            invoice=invoice,
            position=position,
            description=f"Reduced rate item {position}",
            quantity=Decimal("1"),
            unit_price=Decimal("10.045"),
            tax_rate=Decimal("7"),
        )
    invoice.refresh_from_db()
    return invoice
