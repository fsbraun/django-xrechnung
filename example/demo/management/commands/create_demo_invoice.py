"""Create the tutorial fixture using an existing development superuser."""

from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from django_xrechnung.models import XRechnungInvoice
from django_xrechnung.pdf import PDFUnavailable
from django_xrechnung.validation import ValidatorUnavailable

from ...first_invoice import create_demo_invoice


class Command(BaseCommand):
    help = "Create a fictional mixed-VAT invoice and export its validated XML/PDF."

    def add_arguments(self, parser):
        parser.add_argument(
            "--owner", required=True, help="Existing active superuser's login name"
        )
        parser.add_argument("--number", default="INV-DEMO-001")
        parser.add_argument(
            "--output-dir", type=Path, default=settings.DATA_DIR / "invoices"
        )

    def handle(self, *args, **options):
        user_model = get_user_model()
        try:
            owner = user_model.objects.get(
                **{user_model.USERNAME_FIELD: options["owner"]}
            )
        except user_model.DoesNotExist as exc:
            raise CommandError(
                "An existing active superuser is required for this demo."
            ) from exc
        if XRechnungInvoice.objects.filter(invoice_number=options["number"]).exists():
            raise CommandError(
                "Invoice number already exists. Use --number with a new number; existing invoices are unchanged."
            )
        try:
            invoice = create_demo_invoice(owner, options["number"])
        except (
            ValidationError,
            IntegrityError,
            ValidatorUnavailable,
            PDFUnavailable,
        ) as exc:
            message = (
                "; ".join(exc.messages)
                if isinstance(exc, ValidationError)
                else str(exc)
            )
            raise CommandError(message) from exc
        # PK-based export names keep a user-supplied invoice number out of paths.
        try:
            options["output_dir"].mkdir(parents=True, exist_ok=True)
            xml = options["output_dir"] / f"invoice-{invoice.pk}.xml"
            pdf = options["output_dir"] / f"invoice-{invoice.pk}.pdf"
            xml.write_text(invoice.xml_content, encoding="utf-8")
            pdf.write_bytes(bytes(invoice.pdf_content))
        except OSError as exc:
            raise CommandError(
                f"Invoice {invoice.invoice_number} is finalized, but file export failed. Download its stored documents from /xrechnung/invoice/{invoice.pk}/."
            ) from exc
        self.stdout.write(f"{invoice.status} {invoice.total_amount}")
        self.stdout.write(f"XML: {xml}\nPDF: {pdf}")
        self.stdout.write(f"Review: /xrechnung/invoice/{invoice.pk}/")
