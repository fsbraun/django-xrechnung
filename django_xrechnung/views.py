"""Permission-checked invoice views and downloads of finalized artifacts."""

import re
from datetime import date
from functools import wraps

from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import content_disposition_header
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import DetailView, ListView

from .config import config
from .models import XRechnungInvoice
from .pdf import PDFUnavailable
from .services import calculate_totals, finalize_invoice, validate_invoice
from .validation import ValidatorUnavailable
from .vat import exemption_details

VIEW_PERMISSION = "django_xrechnung.view_xrechnunginvoice"
FINALIZE_PERMISSIONS = (
    "django_xrechnung.change_xrechnunginvoice",
    "django_xrechnung.finalize_xrechnunginvoice",
)


def api_permission(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Authentication required"}, status=401)
        if not request.user.is_active or not request.user.has_perm(VIEW_PERMISSION):
            return JsonResponse({"error": "Invoice permission required"}, status=403)
        response = view(request, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    return wrapped


def invoices_for(user):
    return XRechnungInvoice.objects.visible_to(user)


class InvoiceAccessMixin(LoginRequiredMixin, PermissionRequiredMixin):
    permission_required = VIEW_PERMISSION

    def get_queryset(self):
        return invoices_for(self.request.user)

    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class XRechnungInvoiceListView(InvoiceAccessMixin, ListView):
    model = XRechnungInvoice
    template_name = "django_xrechnung/invoice_list.html"
    context_object_name = "invoices"

    def get_paginate_by(self, queryset):
        return max(1, min(int(config.get("PAGINATION_SIZE")), 200))

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .defer(
                "xml_content",
                "pdf_content",
                "validation_report",
                "hybrid_report",
                "embedded_validation_report",
            )
        )
        supplier = self.request.GET.get("supplier")
        if supplier:
            queryset = queryset.filter(supplier_name__icontains=supplier)
        for name, lookup in [
            ("start_date", "invoice_date__gte"),
            ("end_date", "invoice_date__lte"),
        ]:
            if self.request.GET.get(name):
                try:
                    value = date.fromisoformat(self.request.GET[name])
                except ValueError:
                    return queryset.none()
                queryset = queryset.filter(**{lookup: value})
        return queryset


def issue_label(invoice, name):
    """A name the reader recognises for whatever validation complained about."""
    if not name or name == "__all__":
        return gettext("Invoice")
    if name == "line_items":
        return gettext("Invoice lines")
    position = re.match(r"line_(\d+)", name)
    if position:
        return gettext("Line %(position)s") % {"position": position.group(1)}
    try:
        return invoice._meta.get_field(name).verbose_name
    except FieldDoesNotExist:
        return name.replace("_", " ")


def blocking_issues(invoice, lines):
    """What still prevents issuing this draft, found without trying to issue it.

    validate_invoice() is pure Python and needs no validator, so a draft can be
    checked while it is edited instead of only when finalization fails. It does not
    replace finalization: the official rules are applied by the validator, which
    needs the complete document.
    """
    if invoice.status == XRechnungInvoice.Status.FINALIZED:
        return []
    try:
        validate_invoice(invoice, lines)
    except ValidationError as exc:
        grouped = getattr(exc, "message_dict", None) or {"__all__": exc.messages}
        return [
            {"label": issue_label(invoice, field), "messages": messages}
            for field, messages in sorted(grouped.items())
        ]
    return []


def detail_context(invoice, user, errors=None):
    lines = list(invoice.line_items.all())
    return {
        "invoice": invoice,
        "line_items": lines,
        "blocking_issues": blocking_issues(invoice, lines),
        "vat_breakdown": calculate_totals(lines).breakdown,
        "tax_notes": [
            exemption_details(invoice, category)
            for category in sorted({line.tax_category for line in lines})
            if category in {"E", "AE"}
        ],
        "can_finalize": user.has_perms(FINALIZE_PERMISSIONS),
        "errors": errors,
    }


class XRechnungInvoiceDetailView(InvoiceAccessMixin, DetailView):
    model = XRechnungInvoice
    template_name = "django_xrechnung/invoice_detail.html"
    context_object_name = "invoice"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(detail_context(self.object, self.request.user))
        return context


def serialize_invoice(invoice):
    return {
        "id": invoice.pk,
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date.isoformat(),
        "status": invoice.status,
        "supplier_name": invoice.supplier_name,
        "invoice_type": invoice.invoice_type,
        "xml_syntax": invoice.xml_syntax,
        "xml_profile": invoice.xml_profile,
        "pdf_mode": invoice.pdf_mode,
        "xml_sha256": invoice.xml_sha256,
        "pdf_sha256": invoice.pdf_sha256,
        "adjustment_reason": invoice.adjustment_reason,
        "preceding_invoice": {
            "id": invoice.preceding_invoice_id,
            "invoice_number": invoice.preceding_invoice.invoice_number,
            "invoice_date": invoice.preceding_invoice.invoice_date.isoformat(),
        }
        if invoice.preceding_invoice_id
        else None,
        "buyer_name": invoice.buyer_name,
        "net_amount": str(invoice.net_amount),
        "tax_amount": str(invoice.tax_amount),
        "total_amount": str(invoice.total_amount),
        "currency": invoice.currency,
    }


class XRechnungInvoiceApiView:
    @staticmethod
    @require_GET
    @api_permission
    def invoice_list_api(request):
        invoices = invoices_for(request.user).defer(
            "xml_content",
            "pdf_content",
            "validation_report",
            "hybrid_report",
            "embedded_validation_report",
        )
        if request.GET.get("supplier"):
            invoices = invoices.filter(supplier_name__icontains=request.GET["supplier"])
        return JsonResponse(
            {"invoices": [serialize_invoice(invoice) for invoice in invoices]}
        )

    @staticmethod
    @require_GET
    @api_permission
    def invoice_detail_api(request, pk):
        invoice = get_object_or_404(invoices_for(request.user), pk=pk)
        lines = list(invoice.line_items.all())
        data = serialize_invoice(invoice)
        data.update(
            {
                "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
                "supplier_tax_id": invoice.supplier_tax_id,
                "buyer_tax_id": invoice.buyer_tax_id,
                "buyer_reference": invoice.buyer_reference,
                "vat_breakdown": [
                    {
                        "category": category,
                        "rate": str(rate),
                        "taxable_amount": str(taxable),
                        "tax_amount": str(tax),
                        **exemption_details(invoice, category),
                    }
                    for category, rate, taxable, tax in calculate_totals(
                        lines
                    ).breakdown
                ],
                "line_items": [
                    {
                        "position": item.position,
                        "description": item.description,
                        "quantity": str(item.quantity),
                        "unit_code": item.unit_code,
                        "unit_price": str(item.unit_price),
                        "line_total": str(item.line_total),
                        "tax_rate": str(item.tax_rate),
                        "tax_category": item.tax_category,
                    }
                    for item in lines
                ],
            }
        )
        return JsonResponse(data)

    @staticmethod
    @require_GET
    @api_permission
    def invoice_xml_export(request, pk):
        return download(request, pk, "xml")

    @staticmethod
    @require_GET
    @api_permission
    def invoice_pdf_export(request, pk):
        return download(request, pk, "pdf")


def download(request, pk, extension):
    invoice = get_object_or_404(invoices_for(request.user), pk=pk)
    if invoice.status != XRechnungInvoice.Status.FINALIZED:
        return JsonResponse(
            {"error": "Finalize and validate the invoice before downloading."},
            status=409,
        )
    content = invoice.xml_content if extension == "xml" else bytes(invoice.pdf_content)
    response = HttpResponse(
        content,
        content_type="application/xml" if extension == "xml" else "application/pdf",
    )
    response["Content-Disposition"] = content_disposition_header(
        True, f"invoice_{invoice.pk}.{extension}"
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_POST
@api_permission
def invoice_finalize(request, pk):
    invoice = get_object_or_404(invoices_for(request.user), pk=pk)
    if not request.user.has_perms(FINALIZE_PERMISSIONS):
        return JsonResponse(
            {"error": "Change and finalize permissions required"}, status=403
        )
    try:
        finalize_invoice(invoice)
    except ValidationError as exc:
        errors = (
            [
                f"{field}: {', '.join(messages)}"
                for field, messages in exc.message_dict.items()
            ]
            if hasattr(exc, "message_dict")
            else exc.messages
        )
        return render(
            request,
            "django_xrechnung/invoice_detail.html",
            detail_context(invoice, request.user, errors),
            status=422,
        )
    except (ValidatorUnavailable, PDFUnavailable) as exc:
        return render(
            request,
            "django_xrechnung/invoice_detail.html",
            detail_context(invoice, request.user, [str(exc)]),
            status=503,
        )
    return redirect("django_xrechnung:invoice_detail", pk=pk)
