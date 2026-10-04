"""Access checks look in the database the operation works in.

Run with DJANGO_SETTINGS_MODULE=tests.settings_two_databases. Both databases hold
the app's tables, so the same primary key names different invoices in each.
"""

from datetime import date

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError

from django_xrechnung import policy
from django_xrechnung.models import SellerMembership, SellerProfile, XRechnungInvoice
from django_xrechnung.services import replace_lines, update_draft
from tests.settings_two_databases import SECOND_DATABASE

_two = SECOND_DATABASE in settings.DATABASES

pytestmark = [
    pytest.mark.skipif(
        not _two, reason="run with DJANGO_SETTINGS_MODULE=tests.settings_two_databases"
    ),
    pytest.mark.django_db(databases=["default", SECOND_DATABASE] if _two else ["default"]),
]

CODENAMES = ["view_xrechnunginvoice", "change_xrechnunginvoice", "add_xrechnunginvoice"]


def user_in(alias, name):
    """A user with edit permissions, in one database."""
    User = get_user_model()
    user = User.objects.db_manager(alias).create_user(username=name, password="x")
    user.user_permissions.add(
        *Permission.objects.using(alias).filter(
            content_type__app_label="django_xrechnung", codename__in=CODENAMES
        )
    )
    return User.objects.using(alias).get(pk=user.pk)


def invoice_in(alias, owner_id, number):
    return XRechnungInvoice.objects.using(alias).create(
        invoice_number=number,
        invoice_date=date(2026, 9, 9),
        supplier_name="S",
        buyer_name="Original",
        owner_id=owner_id,
    )


@pytest.fixture
def collision():
    """The actor owns invoice 1 in default; invoice 1 in second is someone else's."""
    actor = user_in("default", "actor")
    mine = invoice_in("default", actor.pk, "MINE")
    user_in(SECOND_DATABASE, "padding")  # so the stranger's id differs from the actor's
    stranger = user_in(SECOND_DATABASE, "stranger")
    theirs = invoice_in(SECOND_DATABASE, stranger.pk, "THEIRS")
    assert mine.pk == theirs.pk and stranger.pk != actor.pk
    return actor, mine, theirs


def test_require_looks_in_the_invoices_own_database(collision):
    actor, mine, theirs = collision
    policy.require(actor, policy.EDIT, mine)
    with pytest.raises(PermissionDenied):
        policy.require(actor, policy.EDIT, theirs)


def test_an_update_cannot_reach_a_same_key_invoice_in_another_database(collision):
    actor, mine, theirs = collision
    with pytest.raises(PermissionDenied):
        update_draft(theirs, {"buyer_name": "Changed"}, actor=actor)
    assert XRechnungInvoice.objects.using(SECOND_DATABASE).get(pk=theirs.pk).buyer_name == "Original"


def test_lines_cannot_be_replaced_across_databases(collision):
    from decimal import Decimal

    from django_xrechnung.line_sources import SourceLine

    actor, mine, theirs = collision
    with pytest.raises(PermissionDenied):
        replace_lines(theirs, [SourceLine(description="X", unit_price=Decimal("1"))], actor=actor)


def test_references_are_checked_in_the_operations_database(collision):
    actor, mine, theirs = collision
    # Seller 1 in default is the actor's; seller 1 in second is not.
    own = SellerProfile.objects.using("default").create(name="Own")
    SellerMembership.objects.using("default").create(seller=own, user=actor)
    foreign = SellerProfile.objects.using(SECOND_DATABASE).create(name="Foreign")
    assert own.pk == foreign.pk
    policy.check_references(actor, {"seller_id": own.pk}, using="default")
    with pytest.raises(ValidationError):
        policy.check_references(actor, {"seller_id": foreign.pk}, using=SECOND_DATABASE)
