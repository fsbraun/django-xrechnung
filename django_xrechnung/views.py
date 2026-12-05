"""Permission-checked invoice views and downloads of finalized artifacts."""

import re
from datetime import date
from functools import wraps

from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import FieldDoesNotExist, PermissionDenied, ValidationError
from django.core.paginator import InvalidPage, Paginator
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import DetailView, ListView

from . import policy
from .config import config
from .models import XRechnungInvoice
from .pdf import PDFUnavailable
from .rules import calculate_totals, invoice_warnings, validate_invoice
from .services import finalize_invoice
from .validation import ValidatorUnavailable
from .vat import exemption_details, suggest_category


def api_permission(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Authentication required"}, status=401)
        if not policy.allowed(request.user, policy.VIEW):
            return JsonResponse({"error": "Invoice permission required"}, status=403)
        response = view(request, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    return wrapped


def invoices_for(user):
    return XRechnungInvoice.objects.visible_to(user)


def page_size(request=None):
    """The configured page size, clamped, with an optional per-request override."""
    size = config.get("PAGINATION_SIZE")
    requested = request.GET.get("page_size") if request else None
    if requested:
        try:
            size = int(requested)
        except (TypeError, ValueError):
            pass
    try:
        return max(1, min(int(size), 200))
    except (TypeError, ValueError):
        # A PAGINATION_SIZE that is not a number is reported by manage.py check;
        # a page still has to render in the meantime.
        return 20


class InvoiceAccessMixin(LoginRequiredMixin, PermissionRequiredMixin):
    permission_required = policy.VIEW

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
        return page_size()

    def get_queryset(self):
        queryset = super().get_queryset()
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
    if name == "total_amount_positive":
        return gettext("Payable amount")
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


def suggested_categories(invoice):
    """What the general EU rules suggest for goods and for services, as codes."""
    return {
        supply: getattr(
            suggest_category(
                invoice.supplier_country,
                invoice.buyer_country,
                supply=supply,
                buyer_vat_id=invoice.buyer_vat_id,
            ),
            "category",
            None,
        )
        for supply in ("goods", "services")
    }


def detail_context(invoice, user, errors=None):
    lines = list(invoice.line_items.prefetch_related("allowance_charges").all())
    return {
        "invoice": invoice,
        "line_items": lines,
        "blocking_issues": blocking_issues(invoice, lines),
        "warnings": (
            invoice_warnings(invoice, lines)
            if invoice.status != XRechnungInvoice.Status.FINALIZED
            else []
        ),
        "totals": calculate_totals(
            lines, invoice.prepaid_amount, invoice.rounding_amount
        ),
        "vat_breakdown": calculate_totals(lines).breakdown,
        "tax_notes": [
            exemption_details(invoice, category)
            for category in sorted({line.tax_category for line in lines})
            if category in {"E", "AE", "K", "G", "O"}
        ],
        "can_finalize": policy.allowed(user, policy.FINALIZE),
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
        "seller": (
            {"id": invoice.seller_id, "name": invoice.seller.name}
            if invoice.seller_id
            else None
        ),
        "invoice_type": invoice.invoice_type,
        "xml_syntax": invoice.xml_syntax,
        "xml_profile": invoice.xml_profile,
        "pdf_mode": invoice.pdf_mode,
        "xml_sha256": invoice.xml_sha256,
        "pdf_sha256": invoice.pdf_sha256,
        "signature_sha256": invoice.signature_sha256,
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
        "prepaid_amount": str(invoice.prepaid_amount),
        "rounding_amount": str(invoice.rounding_amount),
        # What is left to pay: net + tax - prepaid + rounding.
        "total_amount": str(invoice.total_amount),
        "currency": invoice.currency,
    }


class XRechnungInvoiceApiView:
    @staticmethod
    @require_GET
    @api_permission
    def invoice_list_api(request):
        # Paginated like the HTML list, and for the same reason: the number of
        # invoices grows without limit, and one response should not.
        invoices = invoices_for(request.user).select_related("preceding_invoice", "seller")
        if request.GET.get("supplier"):
            invoices = invoices.filter(supplier_name__icontains=request.GET["supplier"])
        paginator = Paginator(invoices, page_size(request))
        try:
            page = paginator.page(request.GET.get("page") or 1)
        except InvalidPage:
            return JsonResponse({"error": "No such page"}, status=404)
        return JsonResponse(
            {
                "invoices": [serialize_invoice(invoice) for invoice in page],
                "count": paginator.count,
                "page": page.number,
                "pages": paginator.num_pages,
                "page_size": paginator.per_page,
            }
        )

    @staticmethod
    @require_GET
    @api_permission
    def invoice_detail_api(request, pk):
        invoice = get_object_or_404(invoices_for(request.user), pk=pk)
        lines = list(invoice.line_items.prefetch_related("allowance_charges").all())
        data = serialize_invoice(invoice)
        data.update(
            {
                "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
                "references": {
                    name: getattr(invoice, name)
                    for name in (
                        "order_reference",
                        "sales_order_reference",
                        "contract_reference",
                        "project_reference",
                        "despatch_advice_reference",
                        "receiving_advice_reference",
                        "tender_reference",
                    )
                    if getattr(invoice, name)
                },
                "delivery": {
                    name: getattr(invoice, name)
                    for name in (
                        "delivery_name",
                        "delivery_location_id",
                        "delivery_street",
                        "delivery_postcode",
                        "delivery_city",
                        "delivery_country",
                    )
                }
                if (invoice.delivery_name or invoice.has_delivery_address)
                else None,
                "supplier_tax_id": invoice.supplier_tax_id,
                "buyer_tax_id": invoice.buyer_tax_id,
                "buyer_reference": invoice.buyer_reference,
                "tax_exemption_code": invoice.tax_exemption_code,
                "tax_currency": invoice.tax_currency,
                "tax_exchange_rate": (
                    None
                    if invoice.tax_exchange_rate is None
                    else str(invoice.tax_exchange_rate)
                ),
                "buyer_vat_check": invoice.buyer_vat_check,
                "warnings": [
                    str(message) for message in invoice_warnings(invoice, lines)
                ]
                if invoice.status != XRechnungInvoice.Status.FINALIZED
                else [],
                "suggested_tax_category": suggested_categories(invoice),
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
                        "allowance_charges": [
                            {
                                "is_charge": row.is_charge,
                                "amount": str(row.amount),
                                "base_amount": (
                                    None
                                    if row.base_amount is None
                                    else str(row.base_amount)
                                ),
                                "percentage": (
                                    None
                                    if row.percentage is None
                                    else str(row.percentage)
                                ),
                                "reason": row.reason,
                                "reason_code": row.reason_code,
                            }
                            for row in item.allowance_charges.all()
                        ],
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

    @staticmethod
    @require_GET
    @api_permission
    def invoice_signature_export(request, pk):
        return download(request, pk, "signature")


def download(request, pk, extension):
    invoice = get_object_or_404(invoices_for(request.user), pk=pk)
    if invoice.status != XRechnungInvoice.Status.FINALIZED:
        return JsonResponse(
            {"error": "Finalize and validate the invoice before downloading."},
            status=409,
        )
    if extension == "signature" and not invoice.signature_sha256:
        return JsonResponse({"error": "This invoice was issued unsigned."}, status=404)
    stored = {"xml": invoice.xml, "pdf": invoice.pdf, "signature": invoice.signature}[
        extension
    ]
    gone = JsonResponse(
        {"error": "The issued document is no longer in storage."}, status=410
    )
    if not stored:
        return gone
    try:
        handle = stored.open("rb")
    except (FileNotFoundError, OSError):
        # Retired through retention.retire() clears the path and is caught above.
        # This is a file that went missing some other way: still gone, and still
        # not something to answer with a server error.
        return gone
    # Streamed rather than read into memory: a hybrid PDF can be megabytes, and the
    # storage may be remote, in which case buffering it here helps nobody.
    response = FileResponse(
        handle,
        content_type="application/pdf" if extension == "pdf" else "application/xml",
        as_attachment=True,
        # The signature refers to the XML by this name; keep the two in step with
        # signing.reference_name().
        filename=f"invoice_{invoice.pk}."
        + ("signature.xml" if extension == "signature" else extension),
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_POST
@api_permission
def invoice_finalize(request, pk):
    # Looked up here as well, to render the review page with any errors.
    invoice = get_object_or_404(invoices_for(request.user), pk=pk)
    try:
        finalize_invoice(invoice, actor=request.user)
    except PermissionDenied:
        return JsonResponse(
            {"error": "Change and finalize permissions required"}, status=403
        )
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
