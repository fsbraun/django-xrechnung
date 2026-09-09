from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import format_html

from .defaults import get_seller_defaults
from .models import XRechnungInvoice, XRechnungLineItem
from .pdf import PDFUnavailable
from .services import finalize_invoice
from .validation import ValidatorUnavailable


def editable(invoice):
    return invoice is None or invoice.status == XRechnungInvoice.Status.DRAFT


class XRechnungLineItemInline(admin.TabularInline):
    model = XRechnungLineItem
    extra = 1
    fields = [
        "position",
        "description",
        "quantity",
        "unit_code",
        "unit_price",
        "line_total",
        "tax_category",
        "tax_rate",
    ]
    readonly_fields = ["line_total"]

    def has_add_permission(self, request, obj=None):
        return editable(obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return editable(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return editable(obj) and super().has_delete_permission(request, obj)


@admin.register(XRechnungInvoice)
class XRechnungInvoiceAdmin(admin.ModelAdmin):
    list_display = [
        "invoice_number",
        "invoice_date",
        "supplier_name",
        "buyer_name",
        "total_amount",
        "currency",
        "status",
    ]
    list_filter = ["status", "invoice_date", "currency"]
    search_fields = ["invoice_number", "supplier_name", "buyer_name", "buyer_reference"]
    readonly_fields = [
        "net_amount",
        "tax_amount",
        "total_amount",
        "status",
        "finalized_at",
        "validator_version",
        "created_at",
        "updated_at",
        "downloads",
    ]
    fieldsets = (
        (
            "Invoice",
            {
                "fields": (
                    "owner",
                    "invoice_number",
                    "invoice_date",
                    "service_date",
                    "invoice_type",
                    "buyer_reference",
                    "status",
                    "downloads",
                )
            },
        ),
        (
            "Supplier",
            {
                "fields": (
                    "supplier_name",
                    "supplier_vat_id",
                    "supplier_identifier",
                    "supplier_tax_id",
                    "supplier_street",
                    "supplier_postcode",
                    "supplier_city",
                    "supplier_country",
                    "supplier_contact_name",
                    "supplier_contact_phone",
                    "supplier_contact_email",
                    "supplier_endpoint",
                    "supplier_endpoint_scheme",
                )
            },
        ),
        (
            "Buyer",
            {
                "fields": (
                    "buyer_name",
                    "buyer_vat_id",
                    "buyer_street",
                    "buyer_postcode",
                    "buyer_city",
                    "buyer_country",
                    "buyer_endpoint",
                    "buyer_endpoint_scheme",
                )
            },
        ),
        (
            "Payment",
            {
                "fields": (
                    "currency",
                    "due_date",
                    "payment_terms",
                    "payment_means_code",
                    "payment_account",
                    "payment_account_name",
                )
            },
        ),
        ("Calculated totals", {"fields": ("net_amount", "tax_amount", "total_amount")}),
        (
            "Metadata",
            {
                "fields": (
                    "finalized_at",
                    "validator_version",
                    "created_at",
                    "updated_at",
                ),
                "classes": ("collapse",),
            },
        ),
    )
    inlines = [XRechnungLineItemInline]
    actions = ["finalize_selected"]

    def get_changeform_initial_data(self, request):
        # Django uses this only for the initial add form, not bound POSTs or edits.
        return get_seller_defaults() | super().get_changeform_initial_data(request)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .visible_to(request.user)
            .defer("xml_content", "pdf_content", "validation_report")
        )

    def get_readonly_fields(self, request, obj=None):
        fields = list(self.readonly_fields)
        if request and not request.user.has_perm(
            "django_xrechnung.manage_all_invoices"
        ):
            fields.append("owner")
        if obj:
            fields.append("invoice_number")
        if not editable(obj):
            fields.extend(field.name for field in self.model._meta.fields)
        return list(dict.fromkeys(fields))

    def save_model(self, request, obj, form, change):
        if not change and obj.owner_id is None:
            obj.owner = request.user
        super().save_model(request, obj, form, change)

    def has_change_permission(self, request, obj=None):
        return editable(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return editable(obj) and super().has_delete_permission(request, obj)

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        if not request.user.has_perms(
            [
                "django_xrechnung.change_xrechnunginvoice",
                "django_xrechnung.finalize_xrechnunginvoice",
            ]
        ):
            actions.pop("finalize_selected", None)
        return actions

    @admin.display(description="Documents")
    def downloads(self, obj):
        if not obj or not obj.pk:
            return "Save the invoice and its lines first."
        detail = reverse("django_xrechnung:invoice_detail", args=[obj.pk])
        if editable(obj):
            return format_html('<a href="{}">Review and finalize invoice</a>', detail)
        return format_html(
            '<a href="{}">Download XML</a> · <a href="{}">Download PDF</a>',
            reverse("django_xrechnung:api_invoice_xml", args=[obj.pk]),
            reverse("django_xrechnung:api_invoice_pdf", args=[obj.pk]),
        )

    @admin.action(
        description="Validate and finalize selected invoices", permissions=["change"]
    )
    def finalize_selected(self, request, queryset):
        if not request.user.has_perm("django_xrechnung.finalize_xrechnunginvoice"):
            self.message_user(request, "Finalize permission required.", messages.ERROR)
            return
        for invoice in queryset.visible_to(request.user):
            try:
                finalize_invoice(invoice)
            except (ValidationError, ValidatorUnavailable, PDFUnavailable) as exc:
                detail = (
                    "; ".join(exc.messages)
                    if isinstance(exc, ValidationError)
                    else str(exc)
                )
                self.message_user(
                    request, f"{invoice.invoice_number}: {detail}", messages.ERROR
                )
            else:
                self.message_user(
                    request,
                    f"{invoice.invoice_number}: finalized. XML and PDF are available.",
                    messages.SUCCESS,
                )


@admin.register(XRechnungLineItem)
class XRechnungLineItemAdmin(admin.ModelAdmin):
    list_display = [
        "invoice",
        "position",
        "description",
        "quantity",
        "unit_price",
        "line_total",
        "tax_rate",
    ]
    readonly_fields = ["line_total"]
    search_fields = ["description", "invoice__invoice_number"]
    ordering = ["invoice", "position"]
    actions = None

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(invoice__in=XRechnungInvoice.objects.visible_to(request.user))
        )

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "invoice":
            kwargs["queryset"] = XRechnungInvoice.objects.visible_to(
                request.user
            ).filter(status="draft")
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields + (["invoice"] if obj else [])

    def has_change_permission(self, request, obj=None):
        return (obj is None or editable(obj.invoice)) and super().has_change_permission(
            request, obj
        )

    def has_delete_permission(self, request, obj=None):
        return (obj is None or editable(obj.invoice)) and super().has_delete_permission(
            request, obj
        )
