"""Editable invoice drafts and immutable, validated invoice artifacts."""

import re
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, router, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from . import policy
from .artifacts import (
    artifact_storage,
    attachment_path,
    hybrid_report_path,
    invoice_pdf_path,
    invoice_signature_path,
    invoice_xml_path,
    read_artifact,
    validation_report_path,
)
from .codelists import ENDPOINT_SCHEMES, endpoint_errors, validate_unit_code
from .countries import COUNTRY_CHOICES, CURRENCY_CHOICES
from .inbound_models import Inbox, ReceivedDocument, ValidationAttempt  # noqa: F401
from .languages import DOCUMENT_LANGUAGES
from .profiles import PROFILE_CHOICES, PROFILES
from .rules import apply_totals, calculate_totals, line_amount, money
from .seller_models import (  # noqa: F401
    ApiRequestKey,
    InvoiceNumberCounter,
    InvoiceNumberSeries,
    SellerMembership,
    SellerProfile,
)
from .vat import EXEMPTION_CODE_CHOICES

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


# Stored totals are derived values, and keeping them in step with the lines is a
# model guarantee: saving or deleting a line or an allowance calls these.


def recalculate_line(line, using):
    """Recompute one line's net amount. Caller must hold the parent invoice lock."""
    # Read the allowances back rather than trusting a cache filled before the write.
    line = (
        XRechnungLineItem.objects.using(using)
        .prefetch_related("allowance_charges")
        .get(pk=line.pk)
    )
    line.line_total = line_amount(line)
    models.QuerySet.update(
        XRechnungLineItem.objects.using(using).filter(pk=line.pk),
        line_total=line.line_total,
    )
    return line


def recalculate_invoice(invoice, using):
    """Caller must hold the parent invoice lock."""
    lines = invoice.line_items.using(using).prefetch_related("allowance_charges").all()
    apply_totals(
        invoice,
        calculate_totals(lines, invoice.prepaid_amount, invoice.rounding_amount),
    )
    updated = models.QuerySet.update(
        type(invoice).objects.using(using).filter(pk=invoice.pk, status="draft"),
        net_amount=invoice.net_amount,
        tax_amount=invoice.tax_amount,
        total_amount=invoice.total_amount,
        updated_at=timezone.now(),
    )
    if not updated:
        raise ValidationError(_("Finalized invoices cannot be recalculated."))


class InvoiceQuerySet(models.QuerySet):
    def visible_to(self, user):
        if not user.is_authenticated or not user.is_active:
            return self.none()
        if not user.has_perms(policy.VIEW):
            return self.none()
        if user.has_perm(policy.MANAGE_ALL):
            return self
        # Owning the invoice or belonging to its seller. Membership is an addition
        # to ownership, not a replacement: invoices predating seller profiles have
        # no seller and stay reachable by their owner alone.
        return self.filter(
            models.Q(owner=user) | models.Q(seller__memberships__user=user)
        ).distinct()

    def adjustable_by(self, user):
        """Invoices ``user`` may reference as the one a credit note or correction
        adjusts: visible to them, finalized, and not themselves a credit note."""
        return self.visible_to(user).filter(
            status="finalized", invoice_type__in=["380", "384"]
        )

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
    "peppol_ubl": (
        "ubl",
        "peppol_bis_3",
        "plain",
        _("Peppol BIS Billing 3.0 (UBL) + printable PDF"),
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
        choices=PROFILE_CHOICES,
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
    seller = models.ForeignKey(
        SellerProfile,
        verbose_name=_("Seller"),
        null=True,
        blank=True,
        # A seller with issued invoices is part of their record and cannot be
        # deleted out from under them.
        on_delete=models.PROTECT,
        related_name="invoices",
        help_text=_(
            "Which legal entity issues this invoice. Its values are copied onto the "
            "draft; the issued document never reads them back."
        ),
    )
    series = models.ForeignKey(
        InvoiceNumberSeries,
        verbose_name=_("Number series"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="invoices",
        help_text=_(
            "Which series supplies the number. Left empty, the seller's default is "
            "used at finalization."
        ),
    )
    invoice_number = models.CharField(
        _("Invoice number"),
        max_length=100,
        blank=True,
        help_text=_(
            "Leave empty to take the next number from the series when the invoice "
            "is issued. A number given here is used as it stands."
        ),
    )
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
            "Reason or legal basis for the exempt (E) lines. Exempt lines need "
            "this or an exemption code. Intra-community supplies and exports "
            "may give their own wording here; otherwise they carry the standard "
            "notice in the document language."
        ),
    )
    tax_exemption_code = models.CharField(
        _("VAT exemption code"),
        max_length=30,
        blank=True,
        choices=EXEMPTION_CODE_CHOICES,
        help_text=_(
            "BT-121. The VATEX code for the exempt (E) lines. Without a reason, "
            "the invoice states the article it cites."
        ),
    )
    buyer_reference = models.CharField(
        _("Buyer reference"),
        max_length=100,
        blank=True,
        help_text=_("Buyer reference / Leitweg-ID supplied by the recipient"),
    )

    # Document references (BG-3 and the BT-11..BT-17 family). All optional: they
    # identify the paperwork this invoice belongs to, which many buyers require for
    # matching but the standard never demands.
    order_reference = models.CharField(
        _("Purchase order reference"),
        max_length=100,
        blank=True,
        help_text=_("BT-13. The buyer's order number."),
    )
    sales_order_reference = models.CharField(
        _("Sales order reference"),
        max_length=100,
        blank=True,
        help_text=_("BT-14. The seller's own order number."),
    )
    contract_reference = models.CharField(
        _("Contract reference"),
        max_length=100,
        blank=True,
        help_text=_("BT-12. The contract this invoice is issued under."),
    )
    project_reference = models.CharField(
        _("Project reference"),
        max_length=100,
        blank=True,
        help_text=_("BT-11."),
    )
    despatch_advice_reference = models.CharField(
        _("Despatch advice reference"),
        max_length=100,
        blank=True,
        help_text=_("BT-16."),
    )
    receiving_advice_reference = models.CharField(
        _("Receiving advice reference"),
        max_length=100,
        blank=True,
        help_text=_("BT-15."),
    )
    tender_reference = models.CharField(
        _("Tender or lot reference"),
        max_length=100,
        blank=True,
        help_text=_("BT-17. Often required for public-sector invoices."),
    )

    # Where the goods or services went, when that is not the buyer's own address
    # (BG-13 and BG-15). Left empty, the invoice says nothing about delivery beyond
    # the service date.
    delivery_name = models.CharField(
        _("Deliver to name"), max_length=200, blank=True, help_text=_("BT-70.")
    )
    delivery_location_id = models.CharField(
        _("Deliver to location identifier"),
        max_length=100,
        blank=True,
        help_text=_("BT-71."),
    )
    delivery_street = models.CharField(
        _("Deliver to street"), max_length=200, blank=True, help_text=_("BT-75.")
    )
    delivery_postcode = models.CharField(
        _("Deliver to postcode"), max_length=20, blank=True, help_text=_("BT-78.")
    )
    delivery_city = models.CharField(
        _("Deliver to city"), max_length=100, blank=True, help_text=_("BT-77.")
    )
    delivery_country = models.CharField(
        _("Deliver to country"),
        max_length=2,
        default="DE",
        choices=COUNTRY_CHOICES,
        help_text=_("BT-80. Required whenever a delivery address is given (BR-57)."),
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
        choices=COUNTRY_CHOICES,
    )
    supplier_contact_name = models.CharField(
        _("Supplier contact name"), max_length=200, blank=True
    )
    supplier_contact_phone = models.CharField(
        _("Supplier contact phone"), max_length=50, blank=True
    )
    supplier_contact_email = models.EmailField(_("Supplier contact email"), blank=True)
    supplier_endpoint = models.CharField(
        _("Supplier electronic address"),
        max_length=254,
        blank=True,
        help_text=_(
            "Email address, Leitweg-ID, VAT ID or GLN, matching the address scheme"
        ),
    )
    supplier_endpoint_scheme = models.CharField(
        _("Supplier electronic address scheme"),
        max_length=4,
        default="EM",
        choices=ENDPOINT_SCHEMES,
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
        choices=COUNTRY_CHOICES,
    )
    buyer_endpoint = models.CharField(
        _("Buyer electronic address"),
        max_length=254,
        blank=True,
        help_text=_(
            "Email address, Leitweg-ID, VAT ID or GLN, matching the address scheme"
        ),
    )
    buyer_endpoint_scheme = models.CharField(
        _("Buyer electronic address scheme"),
        max_length=4,
        default="EM",
        choices=ENDPOINT_SCHEMES,
    )

    payment_means_code = models.CharField(
        _("Payment means"),
        max_length=3,
        default="58",
        choices=[
            ("58", _("SEPA credit transfer")),
            ("59", _("SEPA direct debit")),
            ("48", _("Card payment")),
        ],
        help_text=_("Decides which payment details the invoice must carry."),
    )
    # Direct debit (BG-19). Required when the payment means is 59, ignored otherwise.
    mandate_reference = models.CharField(
        _("Mandate reference"),
        max_length=35,
        blank=True,
        help_text=_("BT-89. The mandate the debtor signed."),
    )
    creditor_identifier = models.CharField(
        _("Creditor identifier"),
        max_length=35,
        blank=True,
        help_text=_("BT-90. The seller's SEPA creditor identifier."),
    )
    debited_account = models.CharField(
        _("Debited account"),
        max_length=34,
        blank=True,
        help_text=_("BT-91. The IBAN to be debited."),
    )
    # Card payment (BG-18). Only ever the masked tail of the number: this app must
    # not become somewhere a full card number is stored.
    card_account_number = models.CharField(
        _("Card number"),
        max_length=35,
        blank=True,
        help_text=_("BT-87. Masked; at most the last six digits may be given."),
    )
    card_holder_name = models.CharField(
        _("Cardholder name"), max_length=200, blank=True, help_text=_("BT-88.")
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
        _("Currency"), max_length=3, default="EUR", choices=CURRENCY_CHOICES
    )
    tax_currency = models.CharField(
        _("VAT accounting currency"),
        max_length=3,
        blank=True,
        choices=CURRENCY_CHOICES,
        help_text=_(
            "BT-6. The currency the seller accounts for VAT in, when the invoice "
            "is in another one. Leave empty otherwise."
        ),
    )
    tax_exchange_rate = models.DecimalField(
        _("VAT exchange rate"),
        max_digits=18,
        decimal_places=6,
        blank=True,
        null=True,
        validators=[MinValueValidator(Decimal("0.000001"))],
        help_text=_(
            "Units of the VAT accounting currency for one unit of the invoice "
            "currency, at the rate the seller's VAT law prescribes."
        ),
    )
    document_locale = models.CharField(
        _("Document language"),
        max_length=10,
        default="de",
        choices=DOCUMENT_LANGUAGES,
        help_text=_(
            "The language the PDF is written in. A property of the document, not "
            "of whoever is looking at it, so re-rendering is reproducible."
        ),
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
    prepaid_amount = models.DecimalField(
        _("Prepaid amount"),
        blank=True,
        max_digits=12,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(Decimal("0"))],
        help_text=_(
            "BT-113. Already paid for this invoice, for example a deposit. Subtracted "
            "from the amount due; it does not change the VAT."
        ),
    )
    rounding_amount = models.DecimalField(
        _("Rounding amount"),
        blank=True,
        max_digits=4,
        decimal_places=2,
        default=0,
        validators=[
            MinValueValidator(Decimal("-0.99")),
            MaxValueValidator(Decimal("0.99")),
        ],
        help_text=_(
            "BT-114. Signed adjustment that rounds the amount due to a whole unit; "
            "under one currency unit either way."
        ),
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
    # The last check of the buyer VAT ID through the configured VAT_ID_CHECK
    # service, kept as evidence for an exempt or reverse-charge supply. It names
    # the ID it checked, so a later change of the ID leaves it unused.
    buyer_vat_check = models.JSONField(
        _("Buyer VAT ID check"), null=True, blank=True, editable=False
    )
    # A detached XAdES signature over the XML, when SIGNING is configured. The XML
    # itself is left exactly as validated; see django_xrechnung.signing.
    signature = models.FileField(
        _("Signature"),
        blank=True,
        storage=artifact_storage,
        upload_to=invoice_signature_path,
        max_length=500,
        editable=False,
    )
    signature_sha256 = models.CharField(
        _("Signature SHA-256"), max_length=64, blank=True, editable=False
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
        constraints = [
            # Identity is per series, not global: two sellers may legitimately
            # both issue "2026-0001". Drafts have no number yet, and the
            # condition keeps them out of the constraint rather than colliding
            # with each other on the empty string.
            models.UniqueConstraint(
                fields=["series", "invoice_number"],
                condition=~models.Q(invoice_number=""),
                name="unique_invoice_number_per_series",
                # Without this Django reports "Constraint ... is violated", which
                # tells the person filling in the form nothing they can act on.
                violation_error_message=_(
                    "An invoice with this number already exists in this series."
                ),
            ),
            # SQL says no NULL equals another, so the constraint above would not
            # compare two series-less invoices with each other at all — silently
            # dropping the global uniqueness invoice numbers used to have. This
            # keeps exactly that guarantee for invoices that belong to no series.
            models.UniqueConstraint(
                fields=["invoice_number"],
                condition=models.Q(series__isnull=True) & ~models.Q(invoice_number=""),
                name="unique_invoice_number_without_series",
                violation_error_message=_(
                    "An invoice with this number already exists."
                ),
            ),
        ]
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

    @property
    def has_delivery_address(self):
        """Whether BG-15 should be written at all.

        The country has a default, so it cannot decide this on its own: an address
        exists once someone has said where, not merely which country.
        """
        return bool(
            self.delivery_street or self.delivery_postcode or self.delivery_city
        )

    def clean(self):
        super().clean()
        errors = {}
        # Checked here rather than only at finalization: a full card number must
        # never reach the database, not even on a draft nobody issues.
        if self.card_account_number:
            digits = re.sub(r"\D", "", self.card_account_number)
            if len(digits) > 6:
                errors["card_account_number"] = _(
                    "Give at most the last six digits; a full card number cannot be "
                    "stored or sent."
                )
        errors.update(endpoint_errors(self, ("supplier", "buyer")))
        # A seller's series is that seller's gap-free sequence. Numbering another
        # seller's invoice from it would spend one of their numbers.
        if self.series_id and self.series.seller_id is not None:
            if self.series.seller_id != self.seller_id:
                errors["series"] = _("This number series belongs to another seller.")
        profile = PROFILES.get(self.xml_profile)
        if profile is not None:
            if self.xml_syntax not in profile.syntaxes:
                errors["xml_profile"] = _(
                    "%(profile)s cannot be issued in this XML syntax."
                ) % {"profile": profile.label}
            if self.pdf_mode == "facturx" and not (
                profile.hybrid and self.xml_syntax == "cii"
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
                "signature",
                "signature_sha256",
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
            apply_totals(
                self,
                calculate_totals(lines, self.prepaid_amount, self.rounding_amount),
            )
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
        validators=[validate_unit_code],
        help_text=_("UN/ECE unit code, for example C62 (unit), HUR (hour), MON (month)"),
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
            ("Z", _("Zero rated")),
            ("E", _("Exempt from VAT")),
            ("AE", _("Reverse charge")),
            ("K", _("Intra-community supply")),
            ("G", _("Export, VAT not charged")),
            # O cannot be issued as XRechnung 3.0: its BR-DE-14 requires BT-119
            # on every breakdown, while EN 16931's BR-O-10 forbids it for O. The
            # XRechnung profile refuses it; other profiles accept it.
            ("O", _("Not subject to VAT")),
        ],
        help_text=_(
            "Standard-rated lines use a rate of the seller's country; every other "
            "category uses rate 0."
        ),
    )
    tax_rate = models.DecimalField(
        _("Tax rate"),
        max_digits=5,
        decimal_places=2,
        default=Decimal("19.00"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )

    # Where this line came from, when a host filled the invoice from its own
    # records. Plain values rather than a foreign key: the line is a copy, and an
    # issued invoice must not change because the order behind it did.
    source_type = models.CharField(
        _("Source type"),
        max_length=100,
        blank=True,
        help_text=_("What kind of host record this line was billed from."),
    )
    source_id = models.CharField(
        _("Source identifier"),
        max_length=100,
        blank=True,
        help_text=_("Which host record this line was billed from."),
    )
    source_version = models.CharField(
        _("Source version"),
        max_length=100,
        blank=True,
        help_text=_("Which revision of that record was billed."),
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


# What XRechnung permits as an embedded attachment (BT-125). Anything else is
# refused rather than sent and rejected at the far end.
ATTACHMENT_MIME_TYPES = {
    "application/pdf": "pdf",
    "image/png": "png",
    "image/jpeg": "jpg",
    "text/csv": "csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.oasis.opendocument.spreadsheet": "ods",
}

# Embedding is base64 inside the XML, which the validator then has to parse, so
# the ceiling is about what stays processable rather than what a disk can hold.
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


class AttachmentQuerySet(InvoiceQuerySet):
    def visible_to(self, user):
        return self.filter(invoice__in=XRechnungInvoice.objects.visible_to(user))


class XRechnungAttachment(models.Model):
    """A supporting document travelling with the invoice (BG-24).

    Either embedded in the XML (BT-125) or pointed at by URL (BT-124), or neither
    — a bare reference and description is a complete, valid entry.

    An external location is recorded and written out, never fetched. Retrieving a
    URL found in invoice data would make issuance depend on someone else's server
    and turn this application into a request forwarder.
    """

    invoice = models.ForeignKey(
        XRechnungInvoice,
        verbose_name=_("Invoice"),
        on_delete=models.CASCADE,
        related_name="attachments",
    )
    reference = models.CharField(
        _("Reference"),
        max_length=100,
        help_text=_("BT-122. How the document is identified, for example its number."),
    )
    description = models.CharField(
        _("Description"), max_length=200, blank=True, help_text=_("BT-123.")
    )
    external_uri = models.URLField(
        _("External location"),
        max_length=500,
        blank=True,
        help_text=_("BT-124. Recorded and sent as given; never retrieved by this app."),
    )
    file = models.FileField(
        _("Attached document"),
        upload_to=attachment_path,
        storage=artifact_storage,
        blank=True,
        help_text=_("BT-125. Embedded in the XML, so size and type are limited."),
    )
    mime_type = models.CharField(
        _("Media type"),
        max_length=100,
        blank=True,
        choices=[(value, value) for value in sorted(ATTACHMENT_MIME_TYPES)],
    )
    filename = models.CharField(_("File name"), max_length=200, blank=True)

    objects = AttachmentQuerySet.as_manager()

    class Meta:
        verbose_name = _("Attachment")
        verbose_name_plural = _("Attachments")
        ordering = ["pk"]

    def __str__(self):
        return self.filename or self.reference

    def clean(self):
        super().clean()
        errors = {}
        if not self.reference.strip():
            errors["reference"] = _("A supporting document needs a reference (BT-122).")
        if self.file:
            if not self.mime_type:
                errors["mime_type"] = _("State the media type of an embedded document.")
            elif self.mime_type not in ATTACHMENT_MIME_TYPES:
                errors["mime_type"] = _("This media type cannot be attached.")
            if not self.filename.strip():
                errors["filename"] = _("An embedded document needs a file name.")
            if self.file.size > MAX_ATTACHMENT_BYTES:
                errors["file"] = _(
                    "Attachments are limited to %(limit)s MB; this one is %(size)s MB."
                ) % {
                    "limit": MAX_ATTACHMENT_BYTES // (1024 * 1024),
                    "size": round(self.file.size / (1024 * 1024), 1),
                }
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        reject_illegal_text(self)
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            parent = (
                XRechnungInvoice.objects.using(using)
                .select_for_update()
                .get(pk=self.invoice_id)
            )
            if parent.status == XRechnungInvoice.Status.FINALIZED:
                raise ValidationError(
                    _("Attachments of finalized invoices cannot be edited.")
                )
            self.full_clean()
            return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            parent = (
                XRechnungInvoice.objects.using(using)
                .select_for_update()
                .get(pk=self.invoice_id)
            )
            if parent.status == XRechnungInvoice.Status.FINALIZED:
                raise ValidationError(
                    _("Attachments of finalized invoices cannot be deleted.")
                )
            return super().delete(using=using, keep_parents=keep_parents)


class InstalmentQuerySet(InvoiceQuerySet):
    def visible_to(self, user):
        return self.filter(invoice__in=XRechnungInvoice.objects.visible_to(user))


class XRechnungInstalment(models.Model):
    """One payment in an agreed schedule.

    Kept deliberately out of the XML as structured data. EN 16931 has no instalment
    schedule: the pinned validator answers ``[UBL-CR-459] A UBL invoice should not
    include the PaymentTerms Amount`` and ``[UBL-CR-463] ... the PaymentTerms
    PaymentDueDate`` when those elements are present, because they fall outside the
    semantic model. Inventing elements the standard rejects would produce documents
    that pass here and fail elsewhere.

    So a schedule is recorded, checked against the payable amount, and expressed in
    the one place the standard provides: the payment terms text (BT-20), which is
    what a human reads anyway. The due date of the invoice as a whole (BT-9) is
    unaffected.
    """

    invoice = models.ForeignKey(
        XRechnungInvoice,
        verbose_name=_("Invoice"),
        on_delete=models.CASCADE,
        related_name="instalments",
    )
    due_date = models.DateField(_("Due date"))
    amount = models.DecimalField(
        _("Amount"),
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    note = models.CharField(
        _("Note"),
        max_length=200,
        blank=True,
        help_text=_("Optional label, for example the milestone this payment covers."),
    )

    objects = InstalmentQuerySet.as_manager()

    class Meta:
        verbose_name = _("Instalment")
        verbose_name_plural = _("Instalments")
        ordering = ["due_date", "pk"]

    def __str__(self):
        return f"{self.due_date}: {self.amount}"

    def save(self, *args, **kwargs):
        reject_illegal_text(self)
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            parent = (
                XRechnungInvoice.objects.using(using)
                .select_for_update()
                .get(pk=self.invoice_id)
            )
            if parent.status == XRechnungInvoice.Status.FINALIZED:
                raise ValidationError(
                    _("Instalments of finalized invoices cannot be edited.")
                )
            self.full_clean()
            # No recalculation: a schedule divides the payable amount, it does not
            # change it. validate_invoice() checks that the division adds up.
            return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            parent = (
                XRechnungInvoice.objects.using(using)
                .select_for_update()
                .get(pk=self.invoice_id)
            )
            if parent.status == XRechnungInvoice.Status.FINALIZED:
                raise ValidationError(
                    _("Instalments of finalized invoices cannot be deleted.")
                )
            return super().delete(using=using, keep_parents=keep_parents)


class CashDiscountQuerySet(InvoiceQuerySet):
    def visible_to(self, user):
        return self.filter(invoice__in=XRechnungInvoice.objects.visible_to(user))


class XRechnungCashDiscount(models.Model):
    """Skonto: a percentage off the payable amount for paying within some days.

    EN 16931 has no element for it either. XRechnung defines a machine-readable
    form inside the payment terms text instead (BR-DE-18), one line per discount:
    ``#SKONTO#TAGE=14#PROZENT=2.00#``, with ``#BASISBETRAG=n.nn`` before the last
    ``#`` when the discount applies to part of the amount only. The snapshot writes
    those lines; the PDF states the same terms in words.

    The days count from the invoice date. Several rows grade the discount, for
    example 3 % within 7 days and 2 % within 14.
    """

    invoice = models.ForeignKey(
        XRechnungInvoice,
        verbose_name=_("Invoice"),
        on_delete=models.CASCADE,
        related_name="cash_discounts",
    )
    days = models.PositiveSmallIntegerField(
        _("Days"),
        validators=[MinValueValidator(1)],
        help_text=_("Days after the invoice date within which the discount applies"),
    )
    percentage = models.DecimalField(
        _("Percentage"),
        max_digits=4,
        decimal_places=2,
        validators=[
            MinValueValidator(Decimal("0.01")),
            MaxValueValidator(Decimal("99.99")),
        ],
    )
    base_amount = models.DecimalField(
        _("Base amount"),
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text=_(
            "Only when the discount applies to part of the payable amount; leave "
            "empty for the whole amount"
        ),
    )

    objects = CashDiscountQuerySet.as_manager()

    class Meta:
        verbose_name = _("Cash discount")
        verbose_name_plural = _("Cash discounts")
        ordering = ["days", "pk"]
        unique_together = [("invoice", "days")]

    def __str__(self):
        return f"{self.percentage} % / {self.days}"

    def save(self, *args, **kwargs):
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            parent = (
                XRechnungInvoice.objects.using(using)
                .select_for_update()
                .get(pk=self.invoice_id)
            )
            if parent.status == XRechnungInvoice.Status.FINALIZED:
                raise ValidationError(
                    _("Cash discounts of finalized invoices cannot be edited.")
                )
            self.full_clean()
            # No recalculation: the discount is an offer for early payment, not a
            # reduction of the invoice. The payable amount stays what it is.
            return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            parent = (
                XRechnungInvoice.objects.using(using)
                .select_for_update()
                .get(pk=self.invoice_id)
            )
            if parent.status == XRechnungInvoice.Status.FINALIZED:
                raise ValidationError(
                    _("Cash discounts of finalized invoices cannot be deleted.")
                )
            return super().delete(using=using, keep_parents=keep_parents)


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

        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            line, parent = self._locked_line(using)
            result = super().delete(using=using, keep_parents=keep_parents)
            recalculate_line(line, using)
            recalculate_invoice(parent, using)
            return result
