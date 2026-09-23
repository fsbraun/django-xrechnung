"""Receipt evidence is separate from editable outbound invoices."""

import hashlib

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from .artifacts import (
    artifact_storage,
    attempt_extracted_path,
    attempt_report_path,
    read_artifact,
    receipt_original_path,
)


class EvidenceQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Receipt evidence cannot be updated.")

    def delete(self):
        raise ValidationError("Receipt evidence cannot be deleted through the app.")

    def bulk_create(self, *args, **kwargs):
        raise ValidationError("Create receipt evidence with instance.save().")

    def bulk_update(self, *args, **kwargs):
        raise ValidationError("Receipt evidence cannot be updated.")

    def visible_to(self, user):
        if not user.is_authenticated or not user.is_active:
            return self.none()
        if not user.has_perm(f"django_xrechnung.view_{self.model._meta.model_name}"):
            return self.none()
        # The inbound counterpart of manage_all_invoices: a shared mailbox needs
        # someone other than a superuser to be able to work it.
        everything = user.has_perm("django_xrechnung.manage_all_inboxes")
        if self.model is Inbox:
            return self if everything else self.filter(owner=user)
        if not user.has_perm("django_xrechnung.view_inbox"):
            return self.none()
        owner_path = (
            "inbox__owner"
            if self.model is ReceivedDocument
            else "document__inbox__owner"
        )
        return self if everything else self.filter(**{owner_path: user})


class ImmutableEvidence(models.Model):
    objects = EvidenceQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(
                "Receipt evidence is immutable; append a new attempt."
            )
        self.full_clean(validate_unique=False, validate_constraints=False)
        # Force INSERT even for a caller-supplied primary key; never overwrite a row.
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Receipt evidence cannot be deleted through the app.")


class Inbox(ImmutableEvidence):
    name = models.CharField(_("Name"), max_length=200)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Owner"),
        on_delete=models.PROTECT,
        related_name="xrechnung_inboxes",
    )
    seller = models.ForeignKey(
        "django_xrechnung.SellerProfile",
        verbose_name=_("Seller"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="inboxes",
        help_text=_("Which legal entity receives documents here, if any."),
    )
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("Inbox")
        verbose_name_plural = _("Inboxes")
        permissions = [
            (
                "manage_all_inboxes",
                _("Can access inboxes and receipts belonging to any owner"),
            ),
        ]

    def __str__(self):
        return self.name


class ReceivedDocument(ImmutableEvidence):
    inbox = models.ForeignKey(
        Inbox,
        verbose_name=_("Inbox"),
        on_delete=models.PROTECT,
        related_name="documents",
    )
    # The received bytes are kept unchanged for as long as the law requires, so they
    # live in storage rather than in a table that only ever grows.
    original = models.FileField(
        _("Original document"),
        blank=True,
        storage=artifact_storage,
        upload_to=receipt_original_path,
        max_length=500,
        editable=False,
    )
    sha256 = models.CharField(_("SHA-256 digest"), max_length=64, editable=False)
    size = models.PositiveBigIntegerField(_("Size"), editable=False)
    filename = models.CharField(_("Filename"), max_length=255, blank=True)
    media_type = models.CharField(_("Media type"), max_length=100, blank=True)
    received_at = models.DateTimeField(_("Received at"), auto_now_add=True)

    class Meta:
        verbose_name = _("Received document")
        verbose_name_plural = _("Received documents")
        constraints = [
            models.UniqueConstraint(
                fields=["inbox", "sha256"], name="unique_inbox_document_sha256"
            )
        ]

    def save(self, *args, **kwargs):
        # sha256 and size describe the admitted bytes and are set once, here, so a
        # receipt can never disagree with the file it points at. ingest_document()
        # supplies both from the bytes it already read; this covers a caller that
        # does not, at the cost of reading the file back.
        if self._state.adding and not self.sha256:
            data = read_artifact(self.original)
            self.sha256 = hashlib.sha256(data).hexdigest()
            self.size = len(data)
        return super().save(*args, **kwargs)

    @property
    def latest_attempt(self):
        return self.attempts.order_by("-pk").first()

    def __str__(self):
        return self.filename or self.sha256


class ValidationAttempt(ImmutableEvidence):
    class State(models.TextChoices):
        ACCEPTED = "accepted", _("Accepted")
        REJECTED = "rejected", _("Rejected")
        UNAVAILABLE = "unavailable", _("Unavailable")
        UNSUPPORTED = "unsupported", _("Unsupported")
        NOT_RUN = "not_run", _("Not run")

    document = models.ForeignKey(
        ReceivedDocument,
        verbose_name=_("Document"),
        on_delete=models.PROTECT,
        related_name="attempts",
    )
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)
    processing_state = models.CharField(
        _("Processing state"),
        max_length=20,
        choices=[("completed", _("Completed")), ("failed", _("Failed"))],
    )
    validation_state = models.CharField(
        _("Validation state"), max_length=20, choices=State.choices
    )
    parsing_state = models.CharField(
        _("Parsing state"),
        max_length=20,
        choices=State.choices,
        default=State.NOT_RUN,
    )
    reconciliation_state = models.CharField(
        _("Reconciliation state"),
        max_length=20,
        choices=State.choices,
        default=State.NOT_RUN,
    )
    syntax = models.CharField(_("Syntax"), max_length=30, blank=True)
    profile = models.CharField(_("Profile"), max_length=500, blank=True)
    detected_media_type = models.CharField(
        _("Detected media type"), max_length=100, blank=True
    )
    findings = models.JSONField(_("Findings"), default=list, blank=True)
    report = models.FileField(
        _("Validation report"),
        blank=True,
        storage=artifact_storage,
        upload_to=attempt_report_path,
        max_length=500,
        editable=False,
    )
    report_sha256 = models.CharField(
        _("Validation report SHA-256 digest"),
        max_length=64,
        blank=True,
        editable=False,
    )
    extracted_xml = models.FileField(
        _("Extracted XML"),
        blank=True,
        storage=artifact_storage,
        upload_to=attempt_extracted_path,
        max_length=500,
        editable=False,
    )
    extracted_xml_sha256 = models.CharField(
        _("Extracted XML SHA-256 digest"),
        max_length=64,
        blank=True,
        editable=False,
    )
    evidence = models.JSONField(_("Evidence"), default=dict, blank=True)
    parsed = models.JSONField(_("Parsed values"), default=dict, blank=True)
    reconciliation = models.JSONField(_("Reconciliation"), default=dict, blank=True)

    class Meta:
        verbose_name = _("Validation attempt")
        verbose_name_plural = _("Validation attempts")

    def save(self, *args, **kwargs):
        # Digests of what was actually stored, computed once when the attempt is
        # created; the files themselves are immutable afterwards. _attempt() passes
        # the digests it computed from the bytes in hand, so the common path does
        # not read back from storage; a caller that does not is still covered.
        for field, digest_field in (
            ("report", "report_sha256"),
            ("extracted_xml", "extracted_xml_sha256"),
        ):
            stored = getattr(self, field)
            if stored and not getattr(self, digest_field):
                digest = hashlib.sha256(read_artifact(stored)).hexdigest()
                setattr(self, digest_field, digest)
        return super().save(*args, **kwargs)
