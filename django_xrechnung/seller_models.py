"""Legal entities that issue invoices, and who may act for them.

One installation can bill for several sellers. A profile holds the seller's own
details and the payment instructions that go with them; creating a draft copies
those values onto the invoice, exactly as ``SELLER_DEFAULTS`` always did.

The copy is the point. A finalized invoice is a record of what was sent, so it
must never read the seller's current address through a foreign key: correcting a
typo in a profile two years from now cannot be allowed to change what an issued
document says. The ``seller`` link on an invoice records *which* entity issued it,
for access control and numbering; every value that reaches the XML is copied.
"""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

# The seller values a draft inherits. Same list as SELLER_DEFAULT_FIELDS, which is
# defined from this one so the two can never drift apart.
PROFILE_FIELDS = (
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
    "payment_means_code",
    "payment_account",
    "payment_account_name",
    "payment_terms",
)


class SellerProfileQuerySet(models.QuerySet):
    def visible_to(self, user):
        if not user.is_authenticated or not user.is_active:
            return self.none()
        if user.has_perm("django_xrechnung.manage_all_invoices"):
            return self
        return self.filter(memberships__user=user).distinct()


class SellerProfile(models.Model):
    """A legal entity this installation issues invoices for."""

    name = models.CharField(
        _("Name"),
        max_length=200,
        unique=True,
        help_text=_("Internal label for this seller; not exported to the invoice."),
    )
    is_active = models.BooleanField(
        _("Active"),
        default=True,
        help_text=_("Inactive sellers keep their invoices but accept no new drafts."),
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
    payment_terms = models.CharField(_("Payment terms"), max_length=500, blank=True)

    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("Updated at"), auto_now=True)

    objects = SellerProfileQuerySet.as_manager()

    class Meta:
        verbose_name = _("Seller Profile")
        verbose_name_plural = _("Seller Profiles")
        ordering = ["name"]

    def __str__(self):
        return self.name

    def draft_defaults(self):
        """The values a new draft inherits, as a plain dict that cannot write back."""
        return {name: getattr(self, name) for name in PROFILE_FIELDS}


class SellerMembership(models.Model):
    """Who may act for a seller.

    This is additive: access is still granted by owning an invoice or by holding
    ``manage_all_invoices``. Membership adds a third route, so a colleague can work
    a seller's invoices without owning each one and without becoming a superuser.
    """

    seller = models.ForeignKey(
        SellerProfile,
        verbose_name=_("Seller"),
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("User"),
        on_delete=models.CASCADE,
        related_name="xrechnung_seller_memberships",
    )
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("Seller Membership")
        verbose_name_plural = _("Seller Memberships")
        constraints = [
            models.UniqueConstraint(
                fields=["seller", "user"], name="unique_seller_membership"
            )
        ]

    def __str__(self):
        return f"{self.user} - {self.seller}"
