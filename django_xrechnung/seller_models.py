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
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from . import policy
from .codelists import ENDPOINT_SCHEMES, endpoint_errors
from .countries import COUNTRY_CHOICES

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
        if user.has_perm(policy.MANAGE_ALL):
            return self
        return self.filter(memberships__user=user).distinct()

    def usable_by(self, user):
        """Sellers ``user`` may put on a draft: visible to them and still issuing.

        The write-side counterpart of ``visible_to``. Every adapter that lets a user
        choose a seller filters with this, so none can offer more than another.
        """
        return self.visible_to(user).filter(is_active=True)


class InvoiceNumberSeriesQuerySet(models.QuerySet):
    def usable_by(self, user):
        """Series ``user`` may number a draft from.

        A seller's series belongs to that seller's sequence, so only someone who may
        issue for the seller may draw from it. The legacy series has no seller and
        is shared, as it always was.
        """
        sellers = SellerProfile.objects.using(self.db).usable_by(user)
        return self.filter(models.Q(seller__in=sellers) | models.Q(seller__isnull=True))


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

    def clean(self):
        super().clean()
        errors = endpoint_errors(self, ("supplier",))
        if errors:
            raise ValidationError(errors)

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


class InvoiceNumberSeries(models.Model):
    """A run of invoice numbers belonging to one seller.

    Numbering is per seller, per series, per year, because that is the unit a
    sequence has to be gap-free within. A series with no seller is the legacy
    series: invoices issued before series existed keep their numbers there, and it
    is where manually numbered invoices are recorded.
    """

    seller = models.ForeignKey(
        SellerProfile,
        verbose_name=_("Seller"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="number_series",
        help_text=_("Empty for the legacy series carrying pre-existing numbers."),
    )
    code = models.CharField(
        _("Code"),
        max_length=20,
        help_text=_("Short identifier used in the numbers this series produces."),
    )
    name = models.CharField(_("Name"), max_length=200, blank=True)
    pattern = models.CharField(
        _("Pattern"),
        max_length=100,
        default="{code}-{year}-{counter:04d}",
        help_text=_(
            "Number format. Available: {code}, {year} and {counter}. It must use "
            "{counter}, and include {year} unless the counter never resets."
        ),
    )
    resets_yearly = models.BooleanField(
        _("Restart each year"),
        default=True,
        help_text=_("Start again at 1 in January. Leave off for a continuous run."),
    )
    is_default = models.BooleanField(
        _("Default for this seller"),
        default=False,
        help_text=_("Used when an invoice names no series of its own."),
    )
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)

    objects = InvoiceNumberSeriesQuerySet.as_manager()

    class Meta:
        verbose_name = _("Invoice Number Series")
        verbose_name_plural = _("Invoice Number Series")
        ordering = ["seller__name", "code"]
        constraints = [
            models.UniqueConstraint(
                fields=["seller", "code"], name="unique_series_code_per_seller"
            ),
            # One default per seller, enforced by the database rather than by a
            # save() that two connections could pass at once.
            models.UniqueConstraint(
                fields=["seller"],
                condition=models.Q(is_default=True),
                name="one_default_series_per_seller",
            ),
        ]

    def __str__(self):
        return f"{self.code} ({self.seller.name})" if self.seller_id else self.code

    def clean(self):
        super().clean()
        errors = {}
        if "{counter}" not in self.pattern and "{counter:" not in self.pattern:
            errors["pattern"] = _("The pattern must contain {counter}.")
        elif not self.resets_yearly and "{year}" in self.pattern:
            # Harmless but misleading: the year would change while the sequence
            # runs on, so the number stops identifying its position in the series.
            errors["pattern"] = _(
                "Remove {year} from a series that does not restart each year."
            )
        elif self.resets_yearly and "{year}" not in self.pattern:
            # This one is not harmless: the counter returns to 1 in January and
            # reissues numbers that already exist.
            errors["pattern"] = _(
                "A series that restarts each year must include {year}, or it will "
                "repeat last year's numbers."
            )
        if not errors:
            try:
                self.format_number(1, 2026)
            except (KeyError, IndexError, ValueError) as exc:
                errors["pattern"] = _("The pattern is not a usable format: %(error)s") % {
                    "error": exc
                }
        if errors:
            raise ValidationError(errors)

    def format_number(self, counter, year):
        return self.pattern.format(code=self.code, year=year, counter=counter)


class InvoiceNumberCounter(models.Model):
    """The next number for one series in one year.

    Deliberately its own table. The counter is the row that concurrent
    finalizations contend on, and keeping it apart from the series means locking
    it does not block anyone editing the series' name or pattern.
    """

    series = models.ForeignKey(
        InvoiceNumberSeries,
        verbose_name=_("Series"),
        on_delete=models.CASCADE,
        related_name="counters",
    )
    # Zero for a series that does not restart, so one row carries the whole run.
    year = models.PositiveIntegerField(_("Year"))
    next_value = models.PositiveIntegerField(_("Next number"), default=1)
    updated_at = models.DateTimeField(_("Updated at"), auto_now=True)

    class Meta:
        verbose_name = _("Invoice Number Counter")
        verbose_name_plural = _("Invoice Number Counters")
        ordering = ["series", "year"]
        constraints = [
            models.UniqueConstraint(
                fields=["series", "year"], name="unique_counter_per_series_year"
            )
        ]

    def __str__(self):
        return f"{self.series}/{self.year}: {self.next_value}"


class ApiRequestKey(models.Model):
    """One recorded write from the API, so a retry does not act twice.

    Scoped to the user as well as the key: one caller's idempotency key must never
    replay another caller's result, or a guessed key would hand back somebody
    else's invoice.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("User"),
        on_delete=models.CASCADE,
        related_name="xrechnung_api_keys",
    )
    key = models.CharField(_("Idempotency key"), max_length=200)
    operation = models.CharField(_("Operation"), max_length=50)
    invoice = models.ForeignKey(
        "django_xrechnung.XRechnungInvoice",
        verbose_name=_("Invoice"),
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="api_request_keys",
    )
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("API Request Key")
        verbose_name_plural = _("API Request Keys")
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "key", "operation"], name="unique_api_request_key"
            )
        ]

    def __str__(self):
        return f"{self.operation}:{self.key}"
