"""Receive or retry through the same permission-scoped service as the admin."""

import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError

from django_xrechnung.inbound import ingest_document, retry_document


class Command(BaseCommand):
    help = "Receive an invoice file or append a processing attempt to a receipt."

    def add_arguments(self, parser):
        parser.add_argument("--user", required=True, help="Existing user login")
        parser.add_argument("--inbox", type=int)
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--file", type=Path)
        group.add_argument("--retry", type=int, metavar="RECEIPT_ID")

    def handle(self, *args, **options):
        model = get_user_model()
        try:
            user = model.objects.get(**{model.USERNAME_FIELD: options["user"]})
            if options["retry"] is not None:
                if options["inbox"] is not None:
                    raise CommandError("--inbox cannot be used with --retry.")
                attempt = retry_document(options["retry"], user=user)
                document = attempt.document
                created = False
            else:
                if options["inbox"] is None:
                    raise CommandError("--inbox is required with --file.")
                with options["file"].open("rb") as stream:
                    document, created = ingest_document(
                        options["inbox"],
                        stream,
                        user=user,
                        filename=options["file"].name,
                    )
                attempt = document.latest_attempt
        except (model.DoesNotExist, PermissionDenied, ValidationError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            json.dumps(
                {
                    "receipt": document.pk,
                    "created": created,
                    "attempt": attempt.pk if attempt else None,
                    "validation": attempt.validation_state if attempt else "not_run",
                    "parsing": attempt.parsing_state if attempt else "not_run",
                    "reconciliation": attempt.reconciliation_state
                    if attempt
                    else "not_run",
                    "findings": attempt.findings if attempt else [],
                }
            )
        )
