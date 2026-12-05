from decimal import Decimal

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext_lazy as _

from . import policy
from .codelists import COMMON_UNITS
from .defaults import get_seller_defaults
from .models import (
    OUTPUT_FORMAT_CHOICES,
    InvoiceNumberCounter,
    InvoiceNumberSeries,
    SellerMembership,
    SellerProfile,
    XRechnungAttachment,
    XRechnungCashDiscount,
    XRechnungInstalment,
    XRechnungInvoice,
    XRechnungLineAllowanceCharge,
    XRechnungLineItem,
)
from .pdf import PDFUnavailable
from .services import check_buyer_vat_id, create_adjustment, finalize_invoice
from .validation import ValidatorUnavailable


class AdjustmentForm(forms.Form):
    invoice_type = forms.ChoiceField(
        label=_("Invoice type"),
        choices=[("381", _("Credit note")), ("384", _("Corrected invoice"))],
    )
    invoice_number = forms.CharField(label=_("Invoice number"), max_length=100)
    invoice_date = forms.DateField(
        label=_("Invoice date"),
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    adjustment_reason = forms.CharField(
        label=_("Adjustment reason"),
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
    )


# Finalizing is seconds of validator and renderer time per invoice, done in the
# request. The list action stays useful for a handful; more belongs in a job.
FINALIZE_LIMIT = 20


def editable(invoice):
    return invoice is None or invoice.status == XRechnungInvoice.Status.DRAFT


class UnitCodeInput(forms.TextInput):
    """Free text for any UN/ECE unit code, suggesting the common ones.

    A select over all two thousand codes would be unusable, and one limited to the
    common units would refuse codes the rules accept.
    """

    def __init__(self, attrs=None):
        super().__init__({"size": 4, **(attrs or {})})

    def render(self, name, value, attrs=None, renderer=None):
        listing = f"{(attrs or {}).get('id') or name}_units"
        field = super().render(name, value, {**(attrs or {}), "list": listing}, renderer)
        options = format_html_join(
            "",
            '<option value="{}">{}</option>',
            ((code, label) for code, label, _short in COMMON_UNITS),
        )
        return format_html('{}<datalist id="{}">{}</datalist>', field, listing, options)


class UnitCodeWidgetMixin:
    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "unit_code":
            kwargs["widget"] = UnitCodeInput
        return super().formfield_for_dbfield(db_field, request, **kwargs)


class XRechnungLineItemInline(UnitCodeWidgetMixin, admin.TabularInline):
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

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)
        field = formset.form.base_fields.get("tax_rate")
        if field is not None and obj is not None:
            # Which rates are usual depends on the seller's country and the date.
            from .countries import country_name, vat_rates
            from .rules import tax_point

            rates = vat_rates(obj.supplier_country, tax_point(obj))
            if rates:
                field.help_text = _(
                    "Standard-rated lines in %(country)s use %(rates)s; every "
                    "other category uses 0."
                ) % {
                    "country": country_name(obj.supplier_country),
                    "rates": ", ".join(
                        f"{rate.normalize():f}"
                        for rate in sorted({rates[0], *rates[1]})
                    ),
                }
        return formset

    # Lines are part of the invoice: the invoice's own permissions decide, as in
    # the JSON API and the services, not separate line-item permissions.
    def has_view_permission(self, request, obj=None):
        return policy.allowed(request.user, policy.VIEW)

    def has_add_permission(self, request, obj=None):
        action = policy.CREATE if obj is None else policy.EDIT
        return editable(obj) and policy.allowed(request.user, action)

    def has_change_permission(self, request, obj=None):
        return editable(obj) and policy.allowed(request.user, policy.EDIT)

    def has_delete_permission(self, request, obj=None):
        return editable(obj) and policy.allowed(request.user, policy.EDIT)


class XRechnungInstalmentInline(admin.TabularInline):
    model = XRechnungInstalment
    extra = 0
    fields = ["due_date", "amount", "note"]

    def has_add_permission(self, request, obj=None):
        return (obj is None or editable(obj)) and super().has_add_permission(
            request, obj
        )

    def has_change_permission(self, request, obj=None):
        return (obj is None or editable(obj)) and super().has_change_permission(
            request, obj
        )

    def has_delete_permission(self, request, obj=None):
        return (obj is None or editable(obj)) and super().has_delete_permission(
            request, obj
        )


class XRechnungCashDiscountInline(admin.TabularInline):
    model = XRechnungCashDiscount
    extra = 0
    fields = ["days", "percentage", "base_amount"]

    def has_add_permission(self, request, obj=None):
        return (obj is None or editable(obj)) and super().has_add_permission(
            request, obj
        )

    def has_change_permission(self, request, obj=None):
        return (obj is None or editable(obj)) and super().has_change_permission(
            request, obj
        )

    def has_delete_permission(self, request, obj=None):
        return (obj is None or editable(obj)) and super().has_delete_permission(
            request, obj
        )


class XRechnungAttachmentInline(admin.TabularInline):
    model = XRechnungAttachment
    extra = 0
    fields = ["reference", "description", "file", "mime_type", "filename", "external_uri"]

    def has_add_permission(self, request, obj=None):
        return (obj is None or editable(obj)) and super().has_add_permission(
            request, obj
        )

    def has_change_permission(self, request, obj=None):
        return (obj is None or editable(obj)) and super().has_change_permission(
            request, obj
        )

    def has_delete_permission(self, request, obj=None):
        return (obj is None or editable(obj)) and super().has_delete_permission(
            request, obj
        )


class XRechnungInvoiceForm(forms.ModelForm):
    """One output choice instead of three fields that must agree with each other."""

    output_format = forms.ChoiceField(
        label=_("Output format"),
        choices=OUTPUT_FORMAT_CHOICES,
        # Optional so a submission that omits it keeps the invoice's current format,
        # rather than making every programmatic POST supply it.
        required=False,
        help_text=_(
            "Sets the XML syntax, profile and PDF together. Only these combinations "
            "can be issued."
        ),
    )

    class Meta:
        model = XRechnungInvoice
        # Excluded rather than merely hidden: otherwise construct_instance() would
        # write the posted values back over the choice applied in clean().
        exclude = ("xml_syntax", "xml_profile", "pdf_mode")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["output_format"].initial = (
            self.instance.output_format or "xrechnung_ubl"
        )

    def clean(self):
        cleaned = super().clean()
        selected = cleaned.get("output_format")
        if selected:
            # Applied before _post_clean() validates the instance, so clean() sees a
            # combination it accepts rather than one the user had to guess.
            self.instance.output_format = selected
        # Omitting these fields entirely leaves the model default in place, but a
        # user who clears the box submits an empty string, which arrives as None
        # against a column that does not accept it. An empty box means zero.
        for name in ("prepaid_amount", "rounding_amount"):
            if name in cleaned and cleaned[name] is None:
                cleaned[name] = Decimal("0")
                setattr(self.instance, name, Decimal("0"))
        return cleaned


@admin.register(XRechnungInvoice)
class XRechnungInvoiceAdmin(admin.ModelAdmin):
    form = XRechnungInvoiceForm
    list_display = [
        "invoice_number",
        "invoice_date",
        "invoice_type",
        "supplier_name",
        "buyer_name",
        "total_amount",
        "currency",
        "status",
    ]
    list_filter = ["status", "invoice_type", "invoice_date", "currency"]
    search_fields = ["invoice_number", "supplier_name", "buyer_name", "buyer_reference"]
    readonly_fields = [
        "net_amount",
        "tax_amount",
        "total_amount",
        "status",
        "finalized_at",
        "validator_version",
        "xml_sha256",
        "pdf_sha256",
        "report_sha256",
        "signature_sha256",
        "evidence",
        "created_at",
        "updated_at",
        "downloads",
        "vat_hints",
    ]
    fieldsets = (
        (
            _("Invoice details"),
            {
                "fields": (
                    "owner",
                    "seller",
                    "series",
                    "invoice_number",
                    "invoice_type",
                    "status",
                    "invoice_date",
                    "service_date",
                    "output_format",
                    "buyer_reference",
                    "downloads",
                )
            },
        ),
        (
            _("Adjustment"),
            {
                "fields": ("preceding_invoice", "adjustment_reason"),
                "description": _(
                    "This draft credits or corrects the invoice shown. Create "
                    "such drafts with the action on the finalized invoice."
                ),
            },
        ),
        (
            _("Supplier details"),
            {
                "fields": (
                    "supplier_name",
                    "supplier_vat_id",
                    "supplier_identifier",
                    "supplier_tax_id",
                )
            },
        ),
        (
            _("Supplier address"),
            {
                "fields": (
                    "supplier_street",
                    "supplier_postcode",
                    "supplier_city",
                    "supplier_country",
                )
            },
        ),
        (
            _("Supplier contact and routing"),
            {
                "fields": (
                    "supplier_contact_name",
                    "supplier_contact_phone",
                    "supplier_contact_email",
                    "supplier_endpoint",
                    "supplier_endpoint_scheme",
                )
            },
        ),
        (
            _("Buyer details"),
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
            _("References"),
            {
                "fields": (
                    "order_reference",
                    "sales_order_reference",
                    "contract_reference",
                    "project_reference",
                    "despatch_advice_reference",
                    "receiving_advice_reference",
                    "tender_reference",
                ),
                "classes": ("collapse",),
                "description": _("Optional paperwork this invoice belongs to."),
            },
        ),
        (
            _("Delivery"),
            {
                "fields": (
                    "delivery_name",
                    "delivery_location_id",
                    "delivery_street",
                    "delivery_postcode",
                    "delivery_city",
                    "delivery_country",
                ),
                "classes": ("collapse",),
                "description": _(
                    "Where the goods or services went, if not the buyer's address."
                ),
            },
        ),
        (
            _("Payment"),
            {
                "fields": (
                    "currency",
                    "tax_currency",
                    "tax_exchange_rate",
                    "due_date",
                    "payment_terms",
                    "payment_means_code",
                    "payment_account",
                    "payment_account_name",
                    "mandate_reference",
                    "creditor_identifier",
                    "debited_account",
                    "card_account_number",
                    "card_holder_name",
                )
            },
        ),
        (
            _("Tax and totals"),
            {
                "fields": (
                    "vat_hints",
                    "tax_exemption_code",
                    "tax_exemption_reason",
                    "net_amount",
                    "tax_amount",
                    "prepaid_amount",
                    "rounding_amount",
                    "total_amount",
                )
            },
        ),
        (
            _("Metadata"),
            {
                "fields": (
                    "finalized_at",
                    "validator_version",
                    "xml_sha256",
                    "pdf_sha256",
                    "report_sha256",
                    "signature_sha256",
                    "evidence",
                    "created_at",
                    "updated_at",
                ),
                "classes": ("collapse",),
            },
        ),
    )
    inlines = [
        XRechnungLineItemInline,
        XRechnungInstalmentInline,
        XRechnungCashDiscountInline,
        XRechnungAttachmentInline,
    ]
    actions = ["finalize_selected", "adjust_selected", "check_vat_ids"]

    def get_urls(self):
        return [
            path(
                "<int:object_id>/adjust/",
                self.admin_site.admin_view(self.adjust_view),
                name="django_xrechnung_xrechnunginvoice_adjust",
            )
        ] + super().get_urls()

    def can_create_adjustment(self, request):
        return policy.allowed(request.user, policy.ADJUST)

    def adjust_view(self, request, object_id):
        if not self.can_create_adjustment(request):
            raise PermissionDenied
        source = get_object_or_404(
            self.get_queryset(request),
            pk=object_id,
            status="finalized",
            invoice_type__in=["380", "384"],
        )
        form = AdjustmentForm(request.POST if request.method == "POST" else None)
        if request.method == "POST" and form.is_valid():
            try:
                draft = create_adjustment(
                    source, actor=request.user, **form.cleaned_data
                )
            except ValidationError as exc:
                # Includes duplicate numbers; no partially copied draft is retained.
                form.add_error(None, "; ".join(exc.messages))
            else:
                self.message_user(
                    request,
                    _(
                        "Draft created. Review lines and payment details before "
                        "finalizing."
                    ),
                    messages.SUCCESS,
                )
                return redirect(
                    "admin:django_xrechnung_xrechnunginvoice_change", draft.pk
                )
        return TemplateResponse(
            request,
            "django_xrechnung/admin_adjustment.html",
            {
                **self.admin_site.each_context(request),
                "title": _("Create credit note or corrected invoice"),
                "opts": self.model._meta,
                "source": source,
                "form": form,
            },
        )

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        # The same querysets the JSON API checks against, so neither adapter can
        # offer a reference the other refuses.
        if db_field.name == "preceding_invoice":
            kwargs["queryset"] = XRechnungInvoice.objects.adjustable_by(request.user)
        if db_field.name == "seller":
            kwargs["queryset"] = SellerProfile.objects.usable_by(request.user)
        if db_field.name == "series":
            kwargs["queryset"] = InvoiceNumberSeries.objects.usable_by(request.user)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.action(
        description=_("Create credit note or corrected invoice"), permissions=["add"]
    )
    def adjust_selected(self, request, queryset):
        if not self.can_create_adjustment(request):
            raise PermissionDenied
        selected = list(queryset.visible_to(request.user)[:2])
        if (
            len(selected) != 1
            or selected[0].status != "finalized"
            or selected[0].is_credit_note
        ):
            self.message_user(
                request,
                _("Select one finalized invoice or corrected invoice."),
                messages.ERROR,
            )
            return
        return redirect(
            "admin:django_xrechnung_xrechnunginvoice_adjust", selected[0].pk
        )

    def get_changeform_initial_data(self, request):
        # Django uses this only for the initial add form, not bound POSTs or edits.
        # With exactly one seller available there is no choice to make, so prefill
        # from it; with several, the setting still supplies whatever it always did
        # and the user picks a seller, which is what they would have to do anyway.
        available = list(
            SellerProfile.objects.visible_to(request.user).filter(is_active=True)[:2]
        )
        seller = available[0] if len(available) == 1 else None
        initial = get_seller_defaults(seller)
        if seller is not None:
            initial["seller"] = seller.pk
        return initial | super().get_changeform_initial_data(request)

    def get_queryset(self, request):
        return super().get_queryset(request).visible_to(request.user)

    def get_readonly_fields(self, request, obj=None):
        fields = list(self.readonly_fields)
        if request and not request.user.has_perm(policy.MANAGE_ALL):
            fields.append("owner")
        if obj:
            fields.append("invoice_number")
        # Fixed when the draft is created, as in the services: corrections come
        # only from the adjust action, which copies the invoice they adjust.
        fields.extend(["invoice_type", "preceding_invoice"])
        if obj is None or not obj.preceding_invoice_id:
            fields.append("adjustment_reason")
        if not editable(obj):
            fields.extend(field.name for field in self.model._meta.fields)
        return list(dict.fromkeys(fields))

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is not None and obj.preceding_invoice_id:
            return fieldsets
        # An ordinary invoice: nothing to adjust, and on a new one no type to show.
        adjustment = {"preceding_invoice", "adjustment_reason"}
        hidden = adjustment | ({"invoice_type"} if obj is None else set())
        return [
            (name, {**options, "fields": tuple(f for f in options["fields"] if f not in hidden)})
            for name, options in fieldsets
            if not set(options["fields"]) <= adjustment
        ]

    def save_model(self, request, obj, form, change):
        if not change and obj.owner_id is None:
            obj.owner = request.user
        super().save_model(request, obj, form, change)

    def has_change_permission(self, request, obj=None):
        return editable(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return editable(obj) and super().has_delete_permission(request, obj)

    def get_actions(self, request, action_location=None):
        # Django 6.1 added action_location and deprecates the one-argument
        # signature, which it detects by parameter name. Declaring the parameter
        # and forwarding it only when supplied works on both 5.2 and 6.1.
        if action_location is None:
            actions = super().get_actions(request)
        else:
            actions = super().get_actions(request, action_location=action_location)
        actions.pop("delete_selected", None)
        if not self.can_create_adjustment(request):
            actions.pop("adjust_selected", None)
        if not policy.allowed(request.user, policy.FINALIZE):
            actions.pop("finalize_selected", None)
        from .config import config

        if not config.get("VAT_ID_CHECK") or not policy.allowed(
            request.user, policy.EDIT
        ):
            actions.pop("check_vat_ids", None)
        return actions

    @admin.display(description=_("VAT hints"))
    def vat_hints(self, obj):
        """The category the EU rules suggest, rate warnings, and the ID check."""
        if not obj or not obj.pk:
            return "-"
        from .rules import buyer_vat_check, invoice_warnings
        from .vat import suggest_category

        rows = []
        for supply, label in (("goods", _("Goods")), ("services", _("Services"))):
            suggestion = suggest_category(
                obj.supplier_country,
                obj.buyer_country,
                supply=supply,
                buyer_vat_id=obj.buyer_vat_id,
            )
            if suggestion:
                rows.append(
                    (
                        label,
                        f"{suggestion.category}: {suggestion.explanation}",
                    )
                )
        if editable(obj):
            lines = list(obj.line_items.all())
            rows.extend((_("Check"), message) for message in invoice_warnings(obj, lines))
        check = buyer_vat_check(obj)
        if check:
            rows.append(
                (
                    _("Buyer VAT ID"),
                    (_("valid, checked %(date)s") if check["valid"] else _(
                        "invalid, checked %(date)s"
                    ))
                    % {"date": check["checked_at"][:10]},
                )
            )
        if not rows:
            return "-"
        return format_html_join(
            "", "<p><strong>{}:</strong> {}</p>", ((str(a), str(b)) for a, b in rows)
        )

    @admin.action(description=_("Check buyer VAT IDs"), permissions=["change"])
    def check_vat_ids(self, request, queryset):
        for invoice in queryset.visible_to(request.user).filter(status="draft")[
            :FINALIZE_LIMIT
        ]:
            label = invoice.invoice_number or invoice.buyer_name
            try:
                result = check_buyer_vat_id(invoice, actor=request.user)
            except PermissionDenied:
                self.message_user(
                    request, _("Edit permission required."), messages.ERROR
                )
                return
            except ValidationError as exc:
                self.message_user(
                    request, f"{label}: {'; '.join(exc.messages)}", messages.ERROR
                )
                continue
            self.message_user(
                request,
                (
                    _("%(invoice)s: %(vat_id)s is valid.")
                    if result["valid"]
                    else _("%(invoice)s: %(vat_id)s is not valid.")
                )
                % {"invoice": label, "vat_id": result["vat_id"]},
                messages.SUCCESS if result["valid"] else messages.WARNING,
            )

    @admin.display(description=_("Documents"))
    def downloads(self, obj):
        if not obj or not obj.pk:
            return _("Save the invoice and its lines first.")
        detail = reverse("django_xrechnung:invoice_detail", args=[obj.pk])
        if editable(obj):
            return format_html(
                '<a href="{}">{}</a>', detail, _("Review and finalize invoice")
            )
        links = format_html(
            '<a href="{}">{}</a> · <a href="{}">{}</a>',
            reverse("django_xrechnung:api_invoice_xml", args=[obj.pk]),
            _("Download XML"),
            reverse("django_xrechnung:api_invoice_pdf", args=[obj.pk]),
            _("Download PDF"),
        )
        if not obj.is_credit_note:
            return format_html(
                '{} · <a href="{}">{}</a>',
                links,
                reverse(
                    "admin:django_xrechnung_xrechnunginvoice_adjust", args=[obj.pk]
                ),
                _("Create credit note or corrected invoice"),
            )
        return links

    @admin.action(
        description=_("Validate and finalize selected invoices"),
        permissions=["change"],
    )
    def finalize_selected(self, request, queryset):
        # Said up front, also for a selection this user cannot see. The service
        # enforces the same rule for every invoice below regardless.
        if not policy.allowed(request.user, policy.FINALIZE):
            self.message_user(
                request, _("Finalize permission required."), messages.ERROR
            )
            return
        selected = queryset.visible_to(request.user)
        # Each invoice is a validator run and a PDF render, in this request. Past a
        # certain number the browser gives up before the work does, which looks like
        # a failure while invoices are still being issued behind it.
        if selected.count() > FINALIZE_LIMIT:
            self.message_user(
                request,
                _(
                    "Select at most %(limit)s invoices: each one is validated and "
                    "rendered while you wait."
                )
                % {"limit": FINALIZE_LIMIT},
                messages.ERROR,
            )
            return
        for invoice in selected:
            try:
                finalize_invoice(invoice, actor=request.user)
            except PermissionDenied:
                # The same for every invoice, so said once.
                self.message_user(
                    request, _("Finalize permission required."), messages.ERROR
                )
                return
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
                    _("%(number)s: finalized. XML and PDF are available.")
                    % {"number": invoice.invoice_number},
                    messages.SUCCESS,
                )


class SellerMembershipInline(admin.TabularInline):
    model = SellerMembership
    extra = 1
    fields = ["user"]
    # Not autocomplete_fields: that would require the host project's user admin to
    # be registered and to declare search_fields, and break its checks if not.
    raw_id_fields = ["user"]


@admin.register(SellerProfile)
class SellerProfileAdmin(admin.ModelAdmin):
    list_display = ["name", "supplier_name", "supplier_vat_id", "is_active"]
    list_filter = ["is_active"]
    search_fields = ["name", "supplier_name", "supplier_vat_id"]
    inlines = [SellerMembershipInline]
    fieldsets = (
        (None, {"fields": ("name", "is_active")}),
        (
            _("Supplier details"),
            {
                "fields": (
                    "supplier_name",
                    "supplier_vat_id",
                    "supplier_identifier",
                    "supplier_tax_id",
                )
            },
        ),
        (
            _("Address and contact"),
            {
                "fields": (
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
            _("Payment"),
            {
                "fields": (
                    "payment_means_code",
                    "payment_account",
                    "payment_account_name",
                    "payment_terms",
                )
            },
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).visible_to(request.user)


class XRechnungLineAllowanceChargeInline(admin.TabularInline):
    """Edited on the line's own page: Django admin has no nested inlines, and these
    belong to a line rather than to the invoice the line inline sits on."""

    model = XRechnungLineAllowanceCharge
    extra = 0
    fields = ["is_charge", "amount", "base_amount", "percentage", "reason", "reason_code"]

    def has_add_permission(self, request, obj=None):
        return (obj is None or editable(obj.invoice)) and super().has_add_permission(
            request, obj
        )

    def has_change_permission(self, request, obj=None):
        return (obj is None or editable(obj.invoice)) and super().has_change_permission(
            request, obj
        )

    def has_delete_permission(self, request, obj=None):
        return (obj is None or editable(obj.invoice)) and super().has_delete_permission(
            request, obj
        )


@admin.register(XRechnungLineItem)
class XRechnungLineItemAdmin(UnitCodeWidgetMixin, admin.ModelAdmin):
    inlines = [XRechnungLineAllowanceChargeInline]
    list_display = [
        "invoice",
        "position",
        "description",
        "quantity",
        "unit_price",
        "line_total",
        "tax_category",
        "tax_rate",
    ]
    readonly_fields = ["line_total"]
    fieldsets = (
        (_("Invoice"), {"fields": ("invoice", "position")}),
        (
            _("Item details"),
            {"fields": ("description", "quantity", "unit_code")},
        ),
        (
            _("Pricing and tax"),
            {
                "fields": (
                    "unit_price",
                    "tax_category",
                    "tax_rate",
                    "line_total",
                )
            },
        ),
    )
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


class InvoiceNumberCounterInline(admin.TabularInline):
    model = InvoiceNumberCounter
    extra = 0
    fields = ["year", "next_value", "updated_at"]
    readonly_fields = ["updated_at"]

    def has_add_permission(self, request, obj=None):
        # Counters appear when a number is first taken. Creating one by hand is a
        # way to skip or repeat numbers by accident.
        return False


@admin.register(InvoiceNumberSeries)
class InvoiceNumberSeriesAdmin(admin.ModelAdmin):
    list_display = ["code", "seller", "pattern", "resets_yearly", "is_default"]
    list_filter = ["resets_yearly", "is_default"]
    search_fields = ["code", "name", "seller__name"]
    inlines = [InvoiceNumberCounterInline]
    fieldsets = (
        (None, {"fields": ("seller", "code", "name", "is_default")}),
        (
            _("Numbering"),
            {
                "fields": ("pattern", "resets_yearly"),
                "description": _(
                    "The pattern accepts {code}, {year} and {counter}, for example "
                    "{code}-{year}-{counter:04d}."
                ),
            },
        ),
    )

    def get_queryset(self, request):
        queryset = super().get_queryset(request).select_related("seller")
        if request.user.has_perm(policy.MANAGE_ALL):
            return queryset
        return queryset.filter(
            models.Q(seller__isnull=True) | models.Q(seller__memberships__user=request.user)
        ).distinct()


# Register the separate, immutable inbound evidence views.
from . import inbound_admin  # noqa: E402, F401
