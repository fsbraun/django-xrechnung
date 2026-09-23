"""Mapping invoices and inboxes to the legal entity that issued or receives them.

The migration that introduced seller profiles deliberately left existing records
unmapped rather than guessing which entity they belong to. Almost all of those
records are finalized, and finalized invoices refuse ordinary edits — so without
this module the upgrade path would be a procedure the application cannot carry
out, which is exactly the trap the retention documentation fell into before
``django_xrechnung.retention`` existed.

Assigning a seller is allowed on a finalized invoice because the link is not part
of the document. It records which entity issued the invoice, for access control
and numbering; every value that reaches the XML was copied onto the invoice when
the draft was made. Nothing here touches stored bytes, hashes or evidence, and
nothing here re-renders or re-validates anything.
"""

from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.utils.translation import gettext_lazy as _


def assign_seller(invoice, seller, *, using=None):
    """Record which seller issued ``invoice``, including a finalized one.

    Returns the refreshed invoice. Raises ``ValidationError`` if the seller is
    inactive, since an entity retired from issuing should not acquire new records.
    """
    from .models import SellerProfile, XRechnungInvoice

    if seller is not None and not isinstance(seller, SellerProfile):
        raise ValidationError(_("Supply a seller profile or None."))
    if seller is not None and not seller.is_active:
        raise ValidationError(_("This seller is no longer active."))

    using = using or invoice._state.db or router.db_for_write(
        XRechnungInvoice, instance=invoice
    )
    with transaction.atomic(using=using):
        # QuerySet.update() directly: the model's manager blocks bulk updates, and
        # save() refuses finalized invoices. Neither guard is about this field.
        updated = models.QuerySet.update(
            XRechnungInvoice.objects.using(using).filter(pk=invoice.pk),
            seller=seller,
        )
        if not updated:
            raise ValidationError(_("This invoice no longer exists."))
    invoice.refresh_from_db()
    return invoice


def assign_seller_to_unmapped(seller, *, queryset=None, using=None):
    """Map every still-unmapped invoice to ``seller``, and report how many.

    For the common upgrade where one installation billed for exactly one entity.
    Pass ``queryset`` to narrow it — check what you are about to claim first, since
    the application cannot tell whether two supplier names mean the same company.
    """
    from .models import SellerProfile, XRechnungInvoice

    if not isinstance(seller, SellerProfile):
        raise ValidationError(_("Supply a seller profile."))
    if not seller.is_active:
        raise ValidationError(_("This seller is no longer active."))

    using = using or router.db_for_write(XRechnungInvoice)
    if queryset is None:
        queryset = XRechnungInvoice.objects.using(using)
    with transaction.atomic(using=using):
        return models.QuerySet.update(
            queryset.filter(seller__isnull=True), seller=seller
        )
