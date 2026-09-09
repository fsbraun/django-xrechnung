from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


@pytest.mark.django_db(transaction=True)
def test_upgrade_preserves_legacy_records_and_makes_them_drafts():
    executor = MigrationExecutor(connection)
    old = [("django_xrechnung", "0001_initial")]
    latest = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate(old)
        apps = executor.loader.project_state(old).apps
        Invoice = apps.get_model("django_xrechnung", "XRechnungInvoice")
        Line = apps.get_model("django_xrechnung", "XRechnungLineItem")
        invoice = Invoice.objects.create(
            invoice_number="LEGACY",
            invoice_date=date(2025, 1, 1),
            supplier_name="Legacy Seller",
            buyer_name="Legacy Buyer",
            total_amount=Decimal("119"),
            tax_amount=Decimal("19"),
            net_amount=None,
            xml_content="<OldInvoice/>",
        )
        Line.objects.create(
            invoice=invoice,
            position=1,
            description="Legacy line",
            quantity=2,
            unit_price=50,
            line_total=None,
        )
        executor = MigrationExecutor(connection)
        executor.migrate(latest)
        apps = executor.loader.project_state(latest).apps
        upgraded = apps.get_model("django_xrechnung", "XRechnungInvoice").objects.get(
            pk=invoice.pk
        )
        assert upgraded.status == "draft" and upgraded.owner_id is None
        assert upgraded.xml_content == "<OldInvoice/>"
        assert upgraded.total_amount == Decimal("119")
        assert upgraded.net_amount == 0
        assert upgraded.line_items.get().line_total == 0
    finally:
        MigrationExecutor(connection).migrate(latest)
