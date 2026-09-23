from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from django_xrechnung.artifacts import read_artifact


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
        # 0010 moved it out of the database; the bytes must survive the move.
        assert read_artifact(upgraded.xml) == b"<OldInvoice/>"
        assert upgraded.total_amount == Decimal("119")
        assert upgraded.net_amount == 0
        assert upgraded.line_items.get().line_total == 0
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "old_name",
    [
        "0005_inbox_receiveddocument_validationattempt_and_more",
        "0006_validationattempt_extracted_xml_and_more",
    ],
)
def test_extraction_migration_preserves_receipt_evidence(old_name):
    import hashlib

    executor = MigrationExecutor(connection)
    old = [("django_xrechnung", old_name)]
    latest = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate(old)
        apps = executor.loader.project_state(old).apps
        user = apps.get_model("auth", "User").objects.create(username="legacy-receiver")
        inbox = apps.get_model("django_xrechnung", "Inbox").objects.create(
            owner_id=user.pk, name="Legacy"
        )
        data = b"%PDF-1.7 legacy original"
        receipt = apps.get_model("django_xrechnung", "ReceivedDocument").objects.create(
            inbox_id=inbox.pk,
            original=data,
            sha256=hashlib.sha256(data).hexdigest(),
            size=len(data),
        )
        attempt = apps.get_model(
            "django_xrechnung", "ValidationAttempt"
        ).objects.create(
            document_id=receipt.pk,
            processing_state="completed",
            validation_state="unsupported",
            report=b"legacy report",
            evidence={"legacy": True},
            **(
                {
                    "extracted_xml": b"<legacy/>",
                    "extracted_xml_sha256": hashlib.sha256(b"<legacy/>").hexdigest(),
                }
                if old_name.startswith("0006")
                else {}
            ),
        )
        executor = MigrationExecutor(connection)
        executor.migrate(latest)
        apps = executor.loader.project_state(latest).apps
        upgraded = apps.get_model("django_xrechnung", "ValidationAttempt").objects.get(
            pk=attempt.pk
        )
        assert read_artifact(upgraded.report) == b"legacy report"
        assert upgraded.evidence == {"legacy": True}
        assert upgraded.parsed == upgraded.reconciliation == {}
        assert upgraded.parsing_state == upgraded.reconciliation_state == "not_run"
        assert read_artifact(upgraded.document.original) == data
        if old_name.startswith("0006"):
            assert read_artifact(upgraded.extracted_xml) == b"<legacy/>"
            assert (
                upgraded.extracted_xml_sha256
                == hashlib.sha256(b"<legacy/>").hexdigest()
            )
        else:
            assert not upgraded.extracted_xml and upgraded.extracted_xml_sha256 == ""

        # Reversing 0010 writes the documents back into the columns. This is the
        # path that has to work if a deployment rolls back: the rows are rewritten
        # and the file columns dropped in the same transaction.
        executor = MigrationExecutor(connection)
        executor.migrate(old)
        old_apps = executor.loader.project_state(old).apps
        restored = old_apps.get_model(
            "django_xrechnung", "ValidationAttempt"
        ).objects.get(pk=attempt.pk)
        assert bytes(restored.report) == b"legacy report"
        assert bytes(restored.document.original) == data
        if old_name.startswith("0006"):
            assert bytes(restored.extracted_xml) == b"<legacy/>"
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
def test_format_migration_marks_legacy_without_rewriting_artifacts():
    executor = MigrationExecutor(connection)
    old = [("django_xrechnung", "0007_validationattempt_parsed_and_more")]
    latest = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate(old)
        apps = executor.loader.project_state(old).apps
        Invoice = apps.get_model("django_xrechnung", "XRechnungInvoice")
        invoice = Invoice.objects.create(
            invoice_number="LEGACY-ISSUED",
            invoice_date=date(2026, 9, 9),
            supplier_name="Seller",
            buyer_name="Buyer",
            status="finalized",
            xml_content="<legacy/>",
            pdf_content=b"%PDF-legacy",
            validation_report="old report",
        )
        executor = MigrationExecutor(connection)
        executor.migrate(latest)
        apps = executor.loader.project_state(latest).apps
        current = apps.get_model("django_xrechnung", "XRechnungInvoice").objects.get(
            pk=invoice.pk
        )
        # 0010 moved these into storage; the point of the test is that their bytes
        # are unchanged by the format migration and the move.
        assert read_artifact(current.xml) == b"<legacy/>"
        assert read_artifact(current.pdf) == b"%PDF-legacy"
        assert read_artifact(current.validation_report) == b"old report"
        assert (current.xml_syntax, current.xml_profile, current.pdf_mode) == (
            "ubl",
            "xrechnung_3",
            "plain",
        )
        assert current.evidence["provenance"] == "legacy-unattested"
        assert not current.xml_sha256 and not current.hybrid_report
        # A fresh executor: the one above has a stale record of what is applied, and
        # 0010's data migration makes the reverse plan depend on it.
        executor = MigrationExecutor(connection)
        executor.migrate(old)
        old_apps = executor.loader.project_state(old).apps
        restored = old_apps.get_model(
            "django_xrechnung", "XRechnungInvoice"
        ).objects.get(pk=invoice.pk)
        assert (
            bytes(restored.pdf_content) == b"%PDF-legacy"
            and restored.validation_report == "old report"
        )
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
def test_seller_profile_is_created_from_settings_without_claiming_old_invoices(settings):
    """0014 gives a single-seller install a profile, and maps nothing on its own.

    Assigning existing invoices would assert that whoever the settings name today
    issued everything already in the database. That is a guess about the past, so
    the migration leaves them visibly unmapped instead.
    """
    settings.DJANGO_XRECHNUNG = {
        **getattr(settings, "DJANGO_XRECHNUNG", {}),
        "SELLER_DEFAULTS": {
            "supplier_name": "Einstellungen GmbH",
            "supplier_vat_id": "DE123456789",
        },
    }
    before = [("django_xrechnung", "0013_sellerprofile_inbox_seller_xrechnunginvoice_seller_and_more")]
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        apps = executor.loader.project_state(before).apps
        Invoice = apps.get_model("django_xrechnung", "XRechnungInvoice")
        invoice = Invoice.objects.create(
            invoice_number="PRE-SELLER",
            invoice_date=date(2025, 1, 1),
            supplier_name="Wer auch immer",
            buyer_name="Buyer",
            total_amount=Decimal("119"),
            tax_amount=Decimal("19"),
            net_amount=Decimal("100"),
        )

        executor = MigrationExecutor(connection)
        executor.migrate(latest)
        apps = executor.loader.project_state(latest).apps
        Profile = apps.get_model("django_xrechnung", "SellerProfile")
        profile = Profile.objects.get(name="Einstellungen GmbH")
        assert profile.supplier_vat_id == "DE123456789"
        # The pre-existing invoice keeps its own supplier name and stays unmapped.
        migrated = apps.get_model("django_xrechnung", "XRechnungInvoice").objects.get(
            pk=invoice.pk
        )
        assert migrated.seller_id is None
        assert migrated.supplier_name == "Wer auch immer"
    finally:
        MigrationExecutor(connection).migrate(latest)
