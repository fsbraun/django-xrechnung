"""Who may do what with outgoing invoices.

One place for the rules every adapter applies: the admin, the JSON API, the
review pages and, given an actor, the services. Two kinds of rule live here.

Actions are named sets of Django permissions. Each includes viewing, because an
invoice the user cannot see is out of reach whatever else they may do.

Which records a user may *reference* on a draft (a seller, a number series, the
invoice a correction adjusts) is decided by the querysets next to ``visible_to``:
``SellerProfile.objects.usable_by``, ``InvoiceNumberSeries.objects.usable_by`` and
``XRechnungInvoice.objects.adjustable_by``. ``check_references`` applies them to
submitted values.

Received documents have their own permissions and are not covered here.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext as _

APP = "django_xrechnung"

#: See every invoice, not only one's own and one's sellers'. Ordinary model
#: permissions still decide what may be done with them.
MANAGE_ALL = f"{APP}.manage_all_invoices"

VIEW = (f"{APP}.view_xrechnunginvoice",)
CREATE = VIEW + (f"{APP}.add_xrechnunginvoice",)
EDIT = VIEW + (f"{APP}.change_xrechnunginvoice",)
FINALIZE = EDIT + (f"{APP}.finalize_xrechnunginvoice",)
# Lines are part of the invoice, so the invoice permissions cover them: there is
# no separate line permission in any action.
ADJUST = CREATE + (f"{APP}.change_xrechnunginvoice",)


def allowed(user, action):
    """Whether ``user`` holds every permission ``action`` needs."""
    return bool(user and user.is_active and user.has_perms(action))


def require(user, action, invoice=None):
    """Raise ``PermissionDenied`` unless ``user`` may perform ``action``.

    With an ``invoice``, the user must also be able to see it, in the database the
    invoice was loaded from: the same primary key may name a different invoice in
    another database. Both failures are the same exception, so a caller cannot tell
    a forbidden invoice from one it is not allowed to know about.
    """
    if not allowed(user, action):
        raise PermissionDenied
    if invoice is not None:
        from .models import XRechnungInvoice

        invoices = XRechnungInvoice.objects
        if invoice._state.db:
            invoices = invoices.using(invoice._state.db)
        visible = invoices.visible_to(user).filter(pk=invoice.pk)
        if not visible.exists():
            raise PermissionDenied


def check_references(user, values, using=None):
    """Refuse a seller, series or preceding invoice the user may not use.

    ``using`` is the database the operation writes to. The admin offers only these
    same querysets as choices. A reference that does not exist and one that
    belongs to someone else get the same answer, so the response cannot be used
    to find out which ids exist.
    """
    from .models import InvoiceNumberSeries, SellerProfile, XRechnungInvoice

    def on(model):
        # In the operation's own database: an id means nothing without it.
        return model.objects.using(using) if using else model.objects

    usable = {
        "seller_id": (
            on(SellerProfile).usable_by(user),
            _("Select a seller you may issue invoices for."),
        ),
        "series_id": (
            on(InvoiceNumberSeries).usable_by(user),
            _("Select a number series you may use."),
        ),
        "preceding_invoice_id": (
            on(XRechnungInvoice).adjustable_by(user),
            _("Select a finalized invoice you may adjust."),
        ),
    }
    errors = {}
    for attname, (queryset, message) in usable.items():
        value = values.get(attname)
        if value is None:
            continue
        try:
            allowed = queryset.filter(pk=value).exists()
        except (TypeError, ValueError, ValidationError):
            allowed = False
        if not allowed:
            errors[attname.removesuffix("_id")] = message
    if errors:
        raise ValidationError(errors)
