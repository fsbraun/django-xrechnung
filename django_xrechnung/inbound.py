"""Public Python services for durable receipt ingestion and explicit retries."""

import copy
import hashlib
from dataclasses import asdict

from django.core.exceptions import (
    ImproperlyConfigured,
    PermissionDenied,
    ValidationError,
)
from django.core.files.base import ContentFile
from django.db import connections, router, transaction
from django.utils.translation import gettext_lazy as _

from .artifacts import file_in_library, read_artifact
from .config import config
from .hooks import document_received, send_after_commit
from .inbound_models import Inbox, ReceivedDocument, ValidationAttempt
from .inbound_processing import ReceiptResult, process_receipt

DEFAULT_LIMITS = {
    "input_bytes": 10 * 1024 * 1024,
    "attachments": 16,
    "expanded_bytes": 20 * 1024 * 1024,
    "xml_depth": 64,
    "seconds": 180,
    "report_bytes": 2 * 1024 * 1024,
    "output_bytes": 64 * 1024,
}


def inbound_limits(settings):
    """Resolve the receipt limits, or raise ImproperlyConfigured for bad settings."""
    supplied = settings.get("INBOUND_LIMITS", {})
    if not isinstance(supplied, dict) or supplied.keys() - DEFAULT_LIMITS.keys():
        raise ImproperlyConfigured(
            "INBOUND_LIMITS must contain only documented limit keys."
        )
    limits = {**DEFAULT_LIMITS, **supplied}
    if any(type(value) is not int or value <= 0 for value in limits.values()):
        raise ImproperlyConfigured("Inbound limits must be positive integers.")
    return limits


def _configuration():
    settings = copy.deepcopy(config.snapshot())
    return settings, inbound_limits(settings)


def _require(user, permission):
    if (
        not user.is_authenticated
        or not user.is_active
        or not user.has_perm(f"django_xrechnung.{permission}")
    ):
        raise PermissionDenied(
            "You do not have permission to receive or process documents."
        )


def _database():
    using = router.db_for_write(ReceivedDocument)
    if connections[using].in_atomic_block or not connections[using].get_autocommit():
        raise ValidationError(
            "Receipt ingestion/retry must run outside an enclosing transaction."
        )
    return using


def create_inbox(*, user, name):
    _require(user, "add_inbox")
    return Inbox.objects.create(owner=user, name=name)


def _read(source, limit):
    if isinstance(source, (bytes, bytearray, memoryview)):
        if len(source) > limit:
            raise ValidationError(
                _("Document exceeds the configured admission byte limit.")
            )
        return bytes(source)
    if not hasattr(source, "read"):
        raise TypeError("Supply bytes or a binary file-like object.")
    chunks = []
    total = 0
    while True:
        chunk = source.read(min(64 * 1024, limit + 1 - total))
        if not isinstance(chunk, bytes):
            raise TypeError("The document stream must return bytes.")
        total += len(chunk)
        if total > limit:
            raise ValidationError(
                _("Document exceeds the configured admission byte limit.")
            )
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def ingest_document(inbox_id, source, *, user, filename="", media_type=""):
    """Return (immutable receipt, created); duplicate bytes are never reprocessed."""
    _require(user, "add_receiveddocument")
    _require(user, "view_receiveddocument")
    using = _database()
    inbox = Inbox.objects.using(using).visible_to(user).filter(pk=inbox_id).first()
    if inbox is None:
        raise PermissionDenied("Inbox is not accessible.")
    settings, limits = _configuration()
    original = _read(source, limits["input_bytes"])
    for value, maximum in ((filename, 255), (media_type, 100)):
        if (
            not isinstance(value, str)
            or len(value) > maximum
            or any(ord(c) < 32 for c in value)
        ):
            raise ValidationError(
                _("Filename/media type contains invalid or excessive metadata.")
            )
    checksum = hashlib.sha256(original).hexdigest()
    # A committed row exists before any untrusted parsing or validator execution.
    with transaction.atomic(using=using, durable=True):
        document, created = ReceivedDocument.objects.using(using).get_or_create(
            inbox=inbox,
            sha256=checksum,
            defaults={
                "original": ContentFile(original, name="receipt.bin"),
                "size": len(original),
                "filename": filename,
                "media_type": media_type,
            },
        )
    if created:
        file_in_library(document.original, kind="receipt", instance=document)
        _attempt(document.pk, using, settings, limits)
        # Only for genuinely new bytes: ingestion is idempotent, so a resubmission
        # must not look to the host like a second arrival.
        send_after_commit(
            document_received, ReceivedDocument, using=using, receipt=document
        )
    return document, created


def retry_document(document_id, *, user):
    """Append an attempt; admission bytes and prior evidence remain untouched."""
    _require(user, "add_validationattempt")
    using = _database()
    document = (
        ReceivedDocument.objects.using(using)
        .visible_to(user)
        .filter(pk=document_id)
        .first()
    )
    if document is None:
        raise PermissionDenied("Receipt is not accessible.")
    settings, limits = _configuration()
    return _attempt(document.pk, using, settings, limits)


def _attempt(document_id, using, settings, limits):
    # Serialize explicit retries per receipt; independent receipts can run in parallel.
    with transaction.atomic(using=using):
        document = (
            ReceivedDocument.objects.using(using)
            .select_for_update()
            .get(pk=document_id)
        )
        try:
            if document.size > limits["input_bytes"]:
                raise ValueError(
                    "Stored document exceeds the current processing byte limit."
                )
            result = process_receipt(read_artifact(document.original), settings, limits)
        except Exception:
            # The receipt has already committed; unexpected processors cannot erase it.
            result = ReceiptResult(
                processing_state="failed",
                validation_state="unavailable",
                findings=["Unexpected processing failure; original bytes retained."],
                evidence={"limits": limits},
            )
        values = asdict(result)
        for field, digest_field in (
            ("report", "report_sha256"),
            ("extracted_xml", "extracted_xml_sha256"),
        ):
            data = values.pop(field)
            # Hashed here, from the bytes just produced, rather than read back out
            # of storage a moment after writing them there.
            values[digest_field] = hashlib.sha256(data).hexdigest() if data else ""
            values[field] = ContentFile(data, name=f"{field}.xml") if data else ""
        attempt = ValidationAttempt.objects.using(using).create(
            document=document, **values
        )
    # Catalogued after the attempt has committed, so a library problem cannot roll
    # back the evidence that the document was processed.
    for field in ("report", "extracted_xml"):
        file_in_library(getattr(attempt, field), kind=field, instance=document)
    return attempt
