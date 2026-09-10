"""Demonstrate receipt, duplicate admission, and an append-only retry."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from django_xrechnung.inbound import create_inbox, ingest_document, retry_document
from django_xrechnung.models import XRechnungInvoice


class Command(BaseCommand):
    help = "Receive a previously generated demo invoice and show a retry."

    def add_arguments(self, parser):
        parser.add_argument("--owner", required=True)
        parser.add_argument("--number", default="INV-DEMO-001")

    def handle(self, *args, **options):
        model = get_user_model()
        try:
            owner = model.objects.get(
                **{model.USERNAME_FIELD: options["owner"]},
                is_active=True,
                is_superuser=True,
            )
            invoice = XRechnungInvoice.objects.get(
                owner=owner, invoice_number=options["number"], status="finalized"
            )
        except (model.DoesNotExist, XRechnungInvoice.DoesNotExist) as exc:
            raise CommandError(
                "An active superuser and their finalized demo invoice are required."
            ) from exc
        inbox = create_inbox(user=owner, name="Demo receipts")
        original = invoice.xml_content.encode("utf-8")
        receipt, _ = ingest_document(
            inbox.pk, original, user=owner, filename="demo.xml"
        )
        first = receipt.latest_attempt
        duplicate, created = ingest_document(inbox.pk, original, user=owner)
        retry = retry_document(receipt.pk, user=owner)
        self.stdout.write(
            f"Receipt {receipt.pk}; duplicate {duplicate.pk}; created={created}"
        )
        for attempt in [first, retry]:
            self.stdout.write(
                f"Attempt {attempt.pk}: validation={attempt.validation_state}, parsing={attempt.parsing_state}, reconciliation={attempt.reconciliation_state}"
            )
        self.stdout.write(
            f"Review: /admin/django_xrechnung/receiveddocument/{receipt.pk}/review/"
        )
