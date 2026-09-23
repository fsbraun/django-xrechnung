"""Editable invoice drafts and immutable, validated invoice artifacts."""

import re
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, router, transaction
from django.utils.translation import gettext_lazy as _

from .artifacts import (
    artifact_storage,
    hybrid_report_path,
    invoice_pdf_path,
    invoice_xml_path,
    read_artifact,
    validation_report_path,
)
from .inbound_models import Inbox, ReceivedDocument, ValidationAttempt  # noqa: F401

# Characters that XML 1.0 forbids outright: the C0 controls except tab, newline
# and carriage return. SQLite stores them and PostgreSQL rejects NUL at the
# driver, so the application rejects them itself to behave the same on both.
ILLEGAL_XML_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def reject_illegal_text(instance):
    """Raise ValidationError for text no supported backend may store or serialize."""
    errors = {
        field.name: "Remove control characters; they cannot appear in an invoice."
        for field in instance._meta.concrete_fields
        if field.editable
        and isinstance(field, (models.CharField, models.TextField))
        and isinstance(getattr(instance, field.attname), str)
        and ILLEGAL_XML_TEXT.search(getattr(instance, field.attname))
    }
    if errors:
        raise ValidationError(errors)


class InvoiceQuerySet(models.QuerySet):
    def visible_to(self, user):
        if not user.is_authenticated or not user.is_active:
            return self.none()
        if not user.has_perm("django_xrechnung.view_xrechnunginvoice"):
            return self.none()
        if user.has_perm("django_xrechnung.manage_all_invoices"):
            return self
        return self.filter(owner=user)

    def update(self, **kwargs):
        raise ValidationError(
            "Use instance.save(); bulk updates bypass invoice safeguards."
        )

    def bulk_create(self, *args, **kwargs):
        raise ValidationError("Create invoices and lines with instance.save().")

    def bulk_update(self, *args, **kwargs):
        raise ValidationError("Update invoices and lines with instance.save().")

    def delete(self):
        with transaction.atomic(using=self.db):
            count, details = 0, {}
            for instance in self.order_by("pk"):
                deleted, labels = instance.delete(using=self.db)
                count += deleted
                for label, amount in labels.items():
                    details[label] = details.get(label, 0) + amount
            return count, details


# The only combinations clean() accepts, as the one decision a user actually makes.
# Stored as three fields because the evidence manifest and the XML/PDF adapters are
# written in terms of them.
OUTPUT_FORMATS = {
    "xrechnung_ubl": ("ubl", "xrechnung_3", "plain", _("XRechnung (UBL) + printable PDF")),
    "xrechnung_cii": ("cii", "xrechnung_3", "plain", _("XRechnung (CII) + printable PDF")),
    "facturx_cii": (
        "cii",
        "facturx_en16931",
        "plain",
        _("Factur-X (CII) + printable PDF"),
    ),
    "facturx_hybrid": (
        "cii",
        "facturx_en16931",
        "facturx",
        _("Factur-X hybrid: one PDF/A-3b with the CII inside"),
    ),
}
OUTPUT_FORMAT_CHOICES = [(key, value[3]) for key, value in OUTPUT_FORMATS.items()]


class XRechnungInvoice(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        FINALIZED = "finalized", _("Finalized")

    xml_syntax = models.CharField(
        _("XML syntax"),
        max_length=10,
        default="ubl",
        choices=[("ubl", _("UBL 2.1")), ("cii", _("CII"))],
    )
    xml_profile = models.CharField(
        _("XML profile"),
        max_length=30,
        default="xrechnung_3",
        choices=[
            ("xrechnung_3", _("XRechnung 3.0")),
            ("facturx_en16931", _("Factur-X EN 16931")),
        ],
    )
    pdf_mode = models.CharField(
        _("PDF mode"),
        max_length=10,
        default="plain",
        choices=[("plain", _("Printable PDF")), ("facturx", _("Factur-X PDF/A-3b"))],
    )

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Owner"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="xrechnung_invoices",
        help_text=_(
            "Only the owner and users with manage-all permission can access this invoice."
        ),
    )
    invoice_number = models.CharField(_("Invoice number"), max_length=100, unique=True)
    invoice_date = models.DateField(_("Invoice date"))
    service_date = models.DateField(
        _("Service date"),
        blank=True,
        null=True,
        help_text=_("Actual delivery or service date"),
    )
    due_date = models.DateField(_("Due date"), blank=True, null=True)
    payment_terms = models.CharField(_("Payment terms"), max_length=500, blank=True)
    invoice_type = models.CharField(
        _("Invoice type"),
        max_length=3,
        default="380",
        choices=[
            ("380", _("Invoice")),
            ("381", _("Credit note")),
            ("384", _("Corrected invoice")),
        ],
    )
    preceding_invoice = models.ForeignKey(
        "self",
        verbose_name=_("Preceding invoice"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="adjustments",
        help_text=_("Finalized invoice being credited or corrected"),
    )
    adjustment_reason = models.CharField(
        _("Adjustment reason"), max_length=500, blank=True
    )
    tax_exemption_reason = models.CharField(
        _("VAT exemption reason"),
        max_length=500,
        blank=True,
        help_text=_(
            "Reason/legal basis for all VAT-exempt (E) lines; required at finalization."
        ),
    )
    buyer_reference = models.CharField(
        _("Buyer reference"),
        max_length=100,
        blank=True,
        help_text=_("Buyer reference / Leitweg-ID supplied by the recipient"),
    )

    supplier_name = models.CharField(_("Supplier name"), max_length=200)
    supplier_tax_id = models.CharField(
        _("Supplier tax ID"),
        max_length=50,
        blank=True,
        help_text=_("National tax registration number (not VAT ID)"),
    )
    supplier_vat_id = models.CharField(_("Supplier VAT ID"), max_length=50, blank=True)
    supplier_identifier = models.CharField(
        _("Supplier identifier"),
        max_length=100,
        blank=True,
        help_text=_(
            "Seller identifier agreed with the buyer; required when no VAT ID is supplied"
        ),
    )
    supplier_street = models.CharField(_("Supplier street"), max_length=200, blank=True)
    supplier_city = models.CharField(_("Supplier city"), max_length=100, blank=True)
    supplier_postcode = models.CharField(
        _("Supplier postcode"), max_length=20, blank=True
    )
    supplier_country = models.CharField(
        _("Supplier country"),
        max_length=2,
        default="DE",
        choices=[("DE", _("Germany"))],
    )
    supplier_contact_name = models.CharField(
        _("Supplier contact name"), max_length=200, blank=True
    )
    supplier_contact_phone = models.CharField(
        _("Supplier contact phone"), max_length=50, blank=True
    )
    supplier_contact_email = models.EmailField(_("Supplier contact email"), blank=True)
    supplier_endpoint = models.EmailField(
        _("Supplier electronic address"),
        blank=True,
        help_text=_("Electronic address (email)"),
    )
    supplier_endpoint_scheme = models.CharField(
        _("Supplier electronic address scheme"),
        max_length=4,
        default="EM",
        choices=[("EM", _("Email"))],
    )

    buyer_name = models.CharField(_("Buyer name"), max_length=200)
    buyer_tax_id = models.CharField(
        _("Buyer tax ID"),
        max_length=50,
        blank=True,
        help_text=_("Legacy national tax ID; not exported as a VAT identifier"),
    )
    buyer_vat_id = models.CharField(_("Buyer VAT ID"), max_length=50, blank=True)
    buyer_street = models.CharField(_("Buyer street"), max_length=200, blank=True)
    buyer_city = models.CharField(_("Buyer city"), max_length=100, blank=True)
    buyer_postcode = models.CharField(_("Buyer postcode"), max_length=20, blank=True)
    buyer_country = models.CharField(
        _("Buyer country"),
        max_length=2,
        default="DE",
        choices=[("DE", _("Germany"))],
    )
    buyer_endpoint = models.EmailField(
        _("Buyer electronic address"),
        blank=True,
        help_text=_("Electronic address (email)"),
    )
    buyer_endpoint_scheme = models.CharField(
        _("Buyer electronic address scheme"),
        max_length=4,
        default="EM",
        choices=[("EM", _("Email"))],
    )

    payment_means_code = models.CharField(
        _("Payment means"),
        max_length=3,
        default="58",
        choices=[("58", _("SEPA credit transfer"))],
    )
    payment_account = models.CharField(
        _("Payment account"),
        max_length=34,
        blank=True,
        help_text=_("IBAN without spaces"),
    )
    payment_account_name = models.CharField(
        _("Payment account name"), max_length=200, blank=True
    )
    currency = models.CharField(
        _("Currency"), max_length=3, default="EUR", choices=[("EUR", _("Euro"))]
    )
    total_amount = models.DecimalField(
        _("Total amount"),
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
    )
    tax_amount = models.DecimalField(
        _("Tax amount"),
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
    )
    net_amount = models.DecimalField(
        _("Net amount"),
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
    )

    status = models.CharField(
        _("Status"),
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
        editable=False,
    )
    # Files, not columns: these grow with every issued invoice and must be keepable
    # for the statutory retention period. The hashes below stay in the database,
    # because they are what the evidence manifest attests.
    xml = models.FileField(
        _("XML"),
        blank=True,
        storage=artifact_storage,
        upload_to=invoice_xml_path,
        max_length=500,
        editable=False,
    )
    pdf = models.FileField(
        _("PDF"),
        blank=True,
        storage=artifact_storage,
        upload_to=invoice_pdf_path,
        max_length=500,
        editable=False,
    )
    validation_report = models.FileField(
        _("Validation report"),
        blank=True,
        storage=artifact_storage,
        upload_to=validation_report_path,
        max_length=500,
        editable=False,
    )
    validator_version = models.CharField(
        _("Validator version"), max_length=100, blank=True, editable=False
    )
    xml_sha256 = models.CharField(
        _("XML SHA-256"), max_length=64, blank=True, editable=False
    )
    pdf_sha256 = models.CharField(
        _("PDF SHA-256"), max_length=64, blank=True, editable=False
    )
    report_sha256 = models.CharField(
        _("Report SHA-256"), max_length=64, blank=True, editable=False
    )
    evidence = models.JSONField(_("Evidence"), default=dict, blank=True, editable=False)
    hybrid_report = models.FileField(
        _("Hybrid report"),
        blank=True,
        storage=artifact_storage,
        upload_to=hybrid_report_path,
        max_length=500,
        editable=False,
    )
    finalized_at = models.DateTimeField(
        _("Finalized at"), null=True, blank=True, editable=False
    )
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("Updated at"), auto_now=True)

    objects = InvoiceQuerySet.as_manager()

    class Meta:
        verbose_name = _("XRechnung Invoice")
        verbose_name_plural = _("XRechnung Invoices")
        ordering = ["-invoice_date", "-created_at"]
        permissions = [
            (
                "finalize_xrechnunginvoice",
                _("Can validate and finalize an invoice"),
            ),
            (
                "manage_all_invoices",
                _("Can access invoices belonging to any owner"),
            ),
        ]

    @property
    def document_title(self):
        return {
            "380": "Rechnung",
            "381": "Rechnungskorrektur (Gutschrift)",
            "384": "Berichtigte Rechnung",
        }.get(self.invoice_type, "Rechnung")

    @property
    def xml_content(self):
        """The issued XML as text. Compatibility reader for the stored file."""
        return read_artifact(self.xml).decode("utf-8")

    @property
    def pdf_content(self):
        """The issued PDF as bytes. Compatibility reader for the stored file."""
        return read_artifact(self.pdf)

    @property
    def output_format(self):
        """The single selection behind xml_syntax, xml_profile and pdf_mode."""
        selected = (self.xml_syntax, self.xml_profile, self.pdf_mode)
        for key, (syntax, profile, mode, _label) in OUTPUT_FORMATS.items():
            if selected == (syntax, profile, mode):
                return key
        return ""

    @output_format.setter
    def output_format(self, key):
        self.xml_syntax, self.xml_profile, self.pdf_mode, _label = OUTPUT_FORMATS[key]

    @property
    def is_credit_note(self):
        return self.invoice_type == "381"

    def clean(self):
        super().clean()
        errors = {}
        if self.xml_syntax == "ubl" and self.xml_profile != "xrechnung_3":
            errors["xml_profile"] = _("UBL output requires the XRechnung profile.")
        if self.pdf_mode == "facturx" and (self.xml_syntax, self.xml_profile) != (
            "cii",
            "facturx_en16931",
        ):
            errors["pdf_mode"] = (
                _("Hybrid output requires CII and the Factur-X EN 16931 profile.")
            )
        if self.invoice_type in {"381", "384"}:
            if not self.preceding_invoice_id:
                errors["preceding_invoice"] = (
                    _("Select the finalized invoice being adjusted.")
                )
            if not (self.adjustment_reason or "").strip():
                errors["adjustment_reason"] = _("Explain the credit or correction.")
        elif self.preceding_invoice_id or self.adjustment_reason:
            errors["invoice_type"] = (
                _("Use a credit note or corrected invoice for adjustments.")
            )
        if self.preceding_invoice_id:
            source = (
                type(self)
                .objects.using(
                    self._state.db or router.db_for_read(type(self), instance=self)
                )
                .filter(pk=self.preceding_invoice_id)
                .first()
            )
            if (
                source is None
                or source.pk == self.pk
                or source.status != self.Status.FINALIZED
                or source.invoice_type not in {"380", "384"}
            ):
                errors["preceding_invoice"] = (
                    _("Reference a finalized invoice or corrected invoice.")
                )
            elif (
                isinstance(self.invoice_date, date)
                and self.invoice_date < source.invoice_date
            ):
                errors["invoice_date"] = (
                    _("The adjustment must not predate its preceding invoice.")
                )
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.get_invoice_type_display()} {self.invoice_number} - {self.supplier_name}"

    def save(self, *args, **kwargs):
        # Deliberately no full_clean() here, unlike XRechnungLineItem.save(): drafts
        # may be incomplete or inconsistent while they are edited. Admin forms and
        # create_adjustment() run clean(), and validate_invoice() enforces clean()
        # plus the supported scope at finalization, so nothing is issued unchecked.
        from .services import apply_totals, calculate_totals

        reject_illegal_text(self)
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            previous = (
                type(self)
                .objects.using(using)
                .select_for_update()
                .filter(pk=self.pk)
                .first()
                if self.pk
                else None
            )
            if previous and previous.status == self.Status.FINALIZED:
                raise ValidationError(_("Finalized invoices cannot be edited."))
            protected = (
                "status",
                # The stored files themselves, not the compatibility readers: those
                # are properties now and would compare equal while the real fields
                # went unguarded.
                "xml",
                "pdf",
                "validation_report",
                "validator_version",
                "xml_sha256",
                "pdf_sha256",
                "report_sha256",
                "evidence",
                "hybrid_report",
                "finalized_at",
            )
            defaults = type(self)()
            if any(
                getattr(self, field) != getattr(previous or defaults, field)
                for field in protected
            ):
                raise ValidationError(
                    "Invoice artifacts and status are managed by finalize_invoice()."
                )
            lines = list(self.line_items.using(using).all()) if previous else []
            apply_totals(self, calculate_totals(lines))
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {
                    "net_amount",
                    "tax_amount",
                    "total_amount",
                    "updated_at",
                }
            super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            current = (
                type(self).objects.using(using).select_for_update().get(pk=self.pk)
            )
            if current.status == self.Status.FINALIZED:
                raise ValidationError(_("Finalized invoices cannot be deleted."))
            return super().delete(using=using, keep_parents=keep_parents)


class LineItemQuerySet(InvoiceQuerySet):
    def visible_to(self, user):
        # Line items have no owner of their own; the parent invoice decides access.
        return self.filter(invoice__in=XRechnungInvoice.objects.visible_to(user))


class XRechnungLineItem(models.Model):
    invoice = models.ForeignKey(
        XRechnungInvoice,
        verbose_name=_("Invoice"),
        on_delete=models.CASCADE,
        related_name="line_items",
    )
    position = models.PositiveIntegerField(
        _("Position"), validators=[MinValueValidator(1)]
    )
    description = models.CharField(
        _("Description"), max_length=500, help_text=_("Item or service name")
    )
    quantity = models.DecimalField(
        _("Quantity"),
        max_digits=10,
        decimal_places=3,
        default=1,
        validators=[MinValueValidator(Decimal("0.001"))],
    )
    unit_code = models.CharField(
        _("Unit"),
        max_length=3,
        default="C62",
        choices=[
            ("C62", _("Unit")),
            ("HUR", _("Hour")),
            ("DAY", _("Day")),
            ("KGM", _("Kilogram")),
        ],
    )
    unit_price = models.DecimalField(
        _("Unit price"),
        max_digits=18,
        decimal_places=6,
        validators=[MinValueValidator(Decimal("0"))],
    )
    line_total = models.DecimalField(
        _("Line total"),
        max_digits=12,
        decimal_places=2,
        default=0,
        editable=False,
    )
    tax_category = models.CharField(
        _("Tax category"),
        max_length=2,
        default="S",
        choices=[
            ("S", _("Standard rated")),
            ("E", _("Exempt from VAT")),
            ("AE", _("Reverse charge")),
        ],
        help_text=_("Use rate 0 for E and AE; standard-rated lines use 7 or 19."),
    )
    tax_rate = models.DecimalField(
        _("Tax rate"),
        max_digits=5,
        decimal_places=2,
        default=Decimal("19.00"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )

    objects = LineItemQuerySet.as_manager()

    class Meta:
        verbose_name = _("XRechnung Line Item")
        verbose_name_plural = _("XRechnung Line Items")
        ordering = ["position"]
        unique_together = [("invoice", "position")]

    def __str__(self):
        return f"Line {self.position}: {self.description}"

    def save(self, *args, **kwargs):
        from .services import line_amount, recalculate_invoice

        reject_illegal_text(self)
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            parent = (
                XRechnungInvoice.objects.using(using)
                .select_for_update()
                .get(pk=self.invoice_id)
            )
            if parent.status == XRechnungInvoice.Status.FINALIZED:
                raise ValidationError(_("Lines of finalized invoices cannot be edited."))
            previous = (
                type(self).objects.using(using).filter(pk=self.pk).first()
                if self.pk
                else None
            )
            if previous and previous.invoice_id != self.invoice_id:
                raise ValidationError(_("A line cannot be moved to another invoice."))
            # Merge partial updates with persisted input before recalculating.
            if previous and kwargs.get("update_fields") is not None:
                for field in self._meta.concrete_fields:
                    if (
                        field.name not in kwargs["update_fields"]
                        and field.name != "line_total"
                    ):
                        setattr(self, field.attname, getattr(previous, field.attname))
            self.line_total = line_amount(self)
            self.full_clean()
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {"line_total"}
            super().save(*args, **kwargs)
            recalculate_invoice(parent, using)

    def delete(self, using=None, keep_parents=False):
        from .services import recalculate_invoice

        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            parent = (
                XRechnungInvoice.objects.using(using)
                .select_for_update()
                .get(pk=self.invoice_id)
            )
            if parent.status == XRechnungInvoice.Status.FINALIZED:
                raise ValidationError(_("Lines of finalized invoices cannot be deleted."))
            result = super().delete(using=using, keep_parents=keep_parents)
            recalculate_invoice(parent, using)
            return result


class LineAllowanceChargeQuerySet(InvoiceQuerySet):
    def visible_to(self, user):
        # Like line items, these have no owner; the invoice at the top decides.
        return self.filter(line__invoice__in=XRechnungInvoice.objects.visible_to(user))


class XRechnungLineAllowanceCharge(models.Model):
    """A discount or surcharge on one invoice line (BG-27 and BG-28).

    One model for both, distinguished by ``is_charge``, because EN 16931 gives them
    the same fields and the same rules with the sign reversed: an allowance reduces
    the line net amount (BT-131) and a charge increases it. Keeping them apart would
    duplicate every field and every check for no gain.

    These never reach the document-level VAT breakdown on their own. They are folded
    into the line net amount and inherit the line's VAT category and rate, which is
    why there is no tax allocation here. Document-level allowances and charges
    (BG-20/BG-21) do carry their own, and are a separate model.
    """

    line = models.ForeignKey(
        XRechnungLineItem,
        verbose_name=_("Line"),
        on_delete=models.CASCADE,
        related_name="allowance_charges",
    )
    is_charge = models.BooleanField(
        _("Charge"),
        default=False,
        help_text=_("A charge adds to the line; an allowance is a discount."),
    )
    amount = models.DecimalField(
        _("Amount"),
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0"))],
        help_text=_("BT-136/BT-141. Always positive; the kind decides the sign."),
    )
    base_amount = models.DecimalField(
        _("Base amount"),
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True,
        validators=[MinValueValidator(Decimal("0"))],
        help_text=_("BT-137/BT-142. Optional, and required when a percentage is given."),
    )
    percentage = models.DecimalField(
        _("Percentage"),
        max_digits=5,
        decimal_places=2,
        blank=True,
        null=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text=_("BT-138/BT-143. Optional; must agree with base amount and amount."),
    )
    reason = models.CharField(
        _("Reason"),
        max_length=500,
        blank=True,
        help_text=_("BT-139/BT-144. Supply a reason or a reason code."),
    )
    reason_code = models.CharField(
        _("Reason code"),
        max_length=10,
        blank=True,
        help_text=_("BT-140/BT-145. UNTDID 5189 for allowances, 7161 for charges."),
    )

    objects = LineAllowanceChargeQuerySet.as_manager()

    class Meta:
        verbose_name = _("Line Allowance or Charge")
        verbose_name_plural = _("Line Allowances and Charges")
        ordering = ["line", "is_charge", "pk"]

    def __str__(self):
        kind = _("Charge") if self.is_charge else _("Allowance")
        return f"{kind}: {self.amount}"

    def clean(self):
        super().clean()
        errors = {}
        if not self.reason.strip() and not self.reason_code.strip():
            # BR-42/BR-44: one of the two, so the recipient can tell what this is.
            errors["reason"] = _("Supply a reason or a reason code.")
        if self.percentage is not None and self.base_amount is None:
            errors["base_amount"] = _("A percentage needs the base amount it applies to.")
        if self.percentage is not None and self.base_amount is not None:
            from .services import money

            expected = money(self.base_amount * self.percentage / Decimal("100"))
            if self.amount != expected:
                errors["amount"] = _(
                    "Amount must equal base amount times percentage (expected %(expected)s)."
                ) % {"expected": expected}
        if errors:
            raise ValidationError(errors)

    def _locked_line(self, using):
        """Lock the invoice this belongs to, and return the line, refusing finalized."""
        line = (
            XRechnungLineItem.objects.using(using)
            .select_related("invoice")
            .get(pk=self.line_id)
        )
        parent = (
            XRechnungInvoice.objects.using(using)
            .select_for_update()
            .get(pk=line.invoice_id)
        )
        if parent.status == XRechnungInvoice.Status.FINALIZED:
            raise ValidationError(
                _("Allowances and charges of finalized invoices cannot be edited.")
            )
        return line, parent

    def save(self, *args, **kwargs):
        from .services import recalculate_invoice, recalculate_line

        reject_illegal_text(self)
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            line, parent = self._locked_line(using)
            previous = (
                type(self).objects.using(using).filter(pk=self.pk).first()
                if self.pk
                else None
            )
            if previous and previous.line_id != self.line_id:
                raise ValidationError(_("This cannot be moved to another line."))
            self.full_clean()
            super().save(*args, **kwargs)
            # The line net amount is derived from these, so both levels move together.
            recalculate_line(line, using)
            recalculate_invoice(parent, using)

    def delete(self, using=None, keep_parents=False):
        from .services import recalculate_invoice, recalculate_line

        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            line, parent = self._locked_line(using)
            result = super().delete(using=using, keep_parents=keep_parents)
            recalculate_line(line, using)
            recalculate_invoice(parent, using)
            return result
