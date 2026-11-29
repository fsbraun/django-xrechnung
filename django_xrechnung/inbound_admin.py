"""Scoped, read-only receipt review with explicit upload and retry actions."""

import io
import json

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections, transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from .artifacts import read_artifact
from .inbound import ingest_document, retry_document
from .inbound_display import invoice_display
from .inbound_models import Inbox, ReceivedDocument, ValidationAttempt


class UploadForm(forms.Form):
    inbox = forms.ModelChoiceField(label=_("Inbox"), queryset=Inbox.objects.none())
    document = forms.FileField(label=_("Document"))


class EvidenceAdmin(admin.ModelAdmin):
    actions = None

    def get_queryset(self, request):
        return super().get_queryset(request).visible_to(request.user)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return [
            field.name
            for field in self.model._meta.fields
            if field.name not in {"original", "report", "extracted_xml"}
        ]


@admin.register(Inbox)
class InboxAdmin(EvidenceAdmin):
    list_display = ("name", "owner", "created_at")
    fieldsets = (
        (_("Inbox details"), {"fields": ("name", "owner")}),
        (_("Metadata"), {"fields": ("created_at",), "classes": ("collapse",)}),
    )


@admin.register(ReceivedDocument)
class ReceivedDocumentAdmin(EvidenceAdmin):
    list_display = (
        "filename",
        "inbox",
        "received_at",
        "size",
        "review_link",
        "invoice_link",
    )
    change_list_template = "admin/django_xrechnung/receipts.html"
    fieldsets = (
        (
            _("Document details"),
            {"fields": ("inbox", "filename", "media_type", "received_at")},
        ),
        (_("Integrity"), {"fields": ("size", "sha256")}),
    )

    @admin.display(description=_("Review"))
    def review_link(self, obj):
        return format_html(
            '<a href="{}">{}</a>',
            reverse("admin:xrechnung_receipt", args=[obj.pk]),
            _("Review receipt"),
        )

    @admin.display(description=_("Invoice"))
    def invoice_link(self, obj):
        return format_html(
            '<a href="{}">{}</a>',
            reverse("admin:xrechnung_invoice", args=[obj.pk]),
            _("View invoice"),
        )

    def get_urls(self):
        wrap = self.admin_site.admin_view

        def non_atomic(view):
            for alias in connections:
                view = transaction.non_atomic_requests(using=alias)(view)
            return view

        return [
            path(
                "upload/",
                non_atomic(wrap(self.upload)),
                name="xrechnung_upload",
            ),
            path("<int:pk>/review/", wrap(self.review), name="xrechnung_receipt"),
            path("<int:pk>/invoice/", wrap(self.invoice), name="xrechnung_invoice"),
            path("<int:pk>/original/", wrap(self.original), name="xrechnung_original"),
            path(
                "<int:pk>/retry/",
                non_atomic(wrap(require_POST(self.retry))),
                name="xrechnung_retry",
            ),
            path(
                "attempt/<int:pk>/<str:kind>/",
                wrap(self.download),
                name="xrechnung_evidence",
            ),
        ] + super().get_urls()

    def upload(self, request):
        if not request.user.has_perms(
            [
                "django_xrechnung.add_receiveddocument",
                "django_xrechnung.view_receiveddocument",
            ]
        ):
            raise PermissionDenied
        form = UploadForm(request.POST or None, request.FILES or None)
        form.fields["inbox"].queryset = Inbox.objects.visible_to(request.user)
        if request.method == "POST" and form.is_valid():
            source = form.cleaned_data["document"]
            try:
                document, _created = ingest_document(
                    form.cleaned_data["inbox"].pk,
                    source,
                    user=request.user,
                    filename=source.name,
                    media_type=source.content_type or "",
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                return redirect("admin:xrechnung_receipt", document.pk)
        return TemplateResponse(
            request,
            "admin/django_xrechnung/receipt_upload.html",
            {
                **self.admin_site.each_context(request),
                "title": _("Receive invoice"),
                "form": form,
            },
        )

    def review(self, request, pk):
        document = get_object_or_404(self.get_queryset(request), pk=pk)
        attempts = (
            ValidationAttempt.objects.visible_to(request.user)
            .filter(document=document)
            .order_by("-pk")
        )
        # The template renders parties, lines, totals and the reconciliation checks
        # as tables from the attempt itself; this is only the collapsed fallback that
        # shows every asserted field and unmodeled XML path verbatim.
        rows = [
            {"attempt": a, "parsed": json.dumps(a.parsed, indent=2, ensure_ascii=False)}
            for a in attempts
        ]
        return TemplateResponse(
            request,
            "admin/django_xrechnung/receipt_review.html",
            {
                **self.admin_site.each_context(request),
                "title": _("Review received invoice"),
                "document": document,
                "rows": rows,
                "can_retry": request.user.has_perm(
                    "django_xrechnung.add_validationattempt"
                ),
            },
        )

    def invoice(self, request, pk):
        """One attempt's snapshot laid out as an invoice.

        Without ``?attempt=`` this is the newest attempt that read any values, so
        a later attempt that failed before parsing does not hide an earlier one.
        """
        document = get_object_or_404(self.get_queryset(request), pk=pk)
        attempts = (
            ValidationAttempt.objects.visible_to(request.user)
            .filter(document=document)
            .order_by("-pk")
        )
        chosen = request.GET.get("attempt")
        if chosen is not None:
            if not chosen.isdecimal():
                raise Http404
            attempt = get_object_or_404(attempts, pk=chosen)
        else:
            attempt = attempts.exclude(parsed={}).first() or attempts.first()
        invoice = invoice_display(attempt.parsed if attempt else None)
        return TemplateResponse(
            request,
            "admin/django_xrechnung/receipt_invoice.html",
            {
                **self.admin_site.each_context(request),
                "title": _("Received invoice"),
                "document": document,
                "attempt": attempt,
                "invoice": invoice,
                "parties": [
                    (_("Supplier"), invoice["supplier"]),
                    (_("Buyer"), invoice["buyer"]),
                ],
            },
        )

    def retry(self, request, pk):
        get_object_or_404(self.get_queryset(request), pk=pk)
        attempt = retry_document(pk, user=request.user)
        messages.success(
            request,
            _("Processing attempt %(number)s recorded.") % {"number": attempt.pk},
        )
        return redirect("admin:xrechnung_receipt", pk)

    @staticmethod
    def attachment(data, filename):
        response = FileResponse(
            io.BytesIO(bytes(data)),
            as_attachment=True,
            filename=filename,
            content_type="application/octet-stream",
        )
        response["X-Content-Type-Options"] = "nosniff"
        return response

    def original(self, request, pk):
        document = get_object_or_404(self.get_queryset(request), pk=pk)
        return self.attachment(read_artifact(document.original), f"receipt-{document.pk}.bin")

    def download(self, request, pk, kind):
        attempt = get_object_or_404(
            ValidationAttempt.objects.visible_to(request.user), pk=pk
        )
        if kind not in {"report", "extracted_xml"} or not getattr(attempt, kind):
            raise Http404
        return self.attachment(read_artifact(getattr(attempt, kind)), f"attempt-{pk}-{kind}.xml")


@admin.register(ValidationAttempt)
class ValidationAttemptAdmin(EvidenceAdmin):
    list_display = (
        "document",
        "created_at",
        "validation_state",
        "parsing_state",
        "reconciliation_state",
    )
    exclude = ("report", "extracted_xml")
    fieldsets = (
        (_("Attempt details"), {"fields": ("document", "created_at")}),
        (
            _("Processing results"),
            {
                "fields": (
                    "processing_state",
                    "validation_state",
                    "parsing_state",
                    "reconciliation_state",
                    "syntax",
                    "profile",
                    "detected_media_type",
                    "findings",
                )
            },
        ),
        (
            _("Extracted and reconciled values"),
            {"fields": ("parsed", "reconciliation")},
        ),
        (
            _("Evidence integrity"),
            {
                "fields": (
                    "report_sha256",
                    "extracted_xml_sha256",
                    "evidence",
                ),
                "classes": ("collapse",),
            },
        ),
    )
