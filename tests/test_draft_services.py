"""create_draft and update_draft: one operation each, trusted or acting as a user."""

import threading
import time
from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections

from django_xrechnung import policy
from django_xrechnung.models import SellerMembership, SellerProfile, XRechnungInvoice
from django_xrechnung.services import (
    StaleDraft,
    create_draft,
    finalize_invoice,
    update_draft,
)
from tests.test_api_write import DRAFT
from tests.validation_helpers import accepted_validation


def user_with(django_user_model, name, *actions):
    user = django_user_model.objects.create_user(username=name, password="x")
    codenames = {permission.split(".")[1] for action in actions for permission in action}
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return django_user_model.objects.get(pk=user.pk)


@pytest.fixture
def writer(django_user_model):
    return user_with(django_user_model, "writer", policy.CREATE, policy.EDIT)


# create_draft


@pytest.mark.django_db
def test_trusted_creation_takes_the_values_as_given(accountant):
    seller = SellerProfile.objects.create(name="S")
    invoice = create_draft({**DRAFT, "owner": accountant, "seller": seller})
    assert invoice.pk and invoice.status == "draft"
    assert (invoice.owner, invoice.seller) == (accountant, seller)


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["status", "total_amount", "xml_sha256", "updated_at", "nonsense"])
def test_creation_refuses_protected_and_unknown_fields(field):
    with pytest.raises(ValidationError, match=field):
        create_draft({**DRAFT, field: "x"})
    assert not XRechnungInvoice.objects.exists()


@pytest.mark.django_db
def test_an_actor_owns_what_they_create_and_cannot_choose_the_owner(writer, accountant):
    assert create_draft(DRAFT, actor=writer).owner == writer
    with pytest.raises(ValidationError, match="owner"):
        create_draft({**DRAFT, "invoice_number": "API-2", "owner": accountant}, actor=writer)


@pytest.mark.django_db
def test_an_actor_needs_create_permission(django_user_model):
    editor = user_with(django_user_model, "editor", policy.EDIT)
    with pytest.raises(PermissionDenied):
        create_draft(DRAFT, actor=editor)


@pytest.mark.django_db
def test_an_actor_may_only_reference_what_they_may_use(writer):
    mine, theirs = SellerProfile.objects.create(name="Mine"), SellerProfile.objects.create(name="Theirs")
    SellerMembership.objects.create(seller=mine, user=writer)
    assert create_draft({**DRAFT, "seller": mine}, actor=writer).seller == mine
    with pytest.raises(ValidationError) as error:
        create_draft({**DRAFT, "invoice_number": "API-2", "seller": theirs}, actor=writer)
    assert list(error.value.message_dict) == ["seller"]


# update_draft


@pytest.mark.django_db
def test_update_accepts_an_invoice_or_its_key(invoice):
    assert update_draft(invoice, {"buyer_name": "A"}).buyer_name == "A"
    assert update_draft(invoice.pk, {"buyer_name": "B"}).buyer_name == "B"
    invoice.refresh_from_db()
    assert invoice.buyer_name == "B"


@pytest.mark.django_db
def test_a_stale_update_is_refused_with_the_current_draft(invoice):
    read = invoice.updated_at
    update_draft(invoice, {"buyer_name": "First"}, expected_updated_at=read)
    with pytest.raises(StaleDraft) as stale:
        update_draft(invoice, {"buyer_name": "Second"}, expected_updated_at=read)
    assert stale.value.invoice.buyer_name == "First"
    invoice.refresh_from_db()
    assert invoice.buyer_name == "First"


@pytest.mark.django_db
def test_finalized_invoices_cannot_be_updated(invoice, monkeypatch):
    monkeypatch.setattr("django_xrechnung.validation.validate_generated", accepted_validation)
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *a, **k: b"pdf")
    finalize_invoice(invoice)
    with pytest.raises(ValidationError, match="Finalized"):
        update_draft(invoice, {"buyer_name": "Late"})


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["status", "owner", "total_amount", "finalized_at"])
def test_update_refuses_protected_fields(invoice, field):
    with pytest.raises(ValidationError, match=field):
        update_draft(invoice, {field: None})


@pytest.mark.django_db
def test_an_actor_cannot_touch_or_probe_invisible_drafts(writer, invoice):
    # Visibility is checked before freshness, so a stale timestamp cannot reveal
    # that someone else's draft exists or when it last changed.
    stale = invoice.updated_at - timedelta(seconds=1)
    for target in (invoice, invoice.pk, 999999):
        with pytest.raises(PermissionDenied):
            update_draft(target, {"buyer_name": "X"}, actor=writer, expected_updated_at=stale)
    invoice.refresh_from_db()
    assert invoice.buyer_name != "X"


@pytest.mark.django_db
def test_trusted_update_of_a_missing_draft_says_so():
    with pytest.raises(XRechnungInvoice.DoesNotExist):
        update_draft(999999, {"buyer_name": "X"})


@pytest.mark.django_db
def test_an_actor_needs_edit_permission(django_user_model, invoice_factory):
    viewer = user_with(django_user_model, "viewer", policy.VIEW)
    with pytest.raises(PermissionDenied):
        update_draft(invoice_factory(owner=viewer), {"buyer_name": "X"}, actor=viewer)


@pytest.mark.django_db
def test_an_actor_edits_their_own_draft_within_their_sellers(writer, invoice_factory):
    mine, theirs = SellerProfile.objects.create(name="Mine"), SellerProfile.objects.create(name="Theirs")
    SellerMembership.objects.create(seller=mine, user=writer)
    draft = invoice_factory(owner=writer)
    assert update_draft(draft, {"seller": mine}, actor=writer).seller == mine
    with pytest.raises(ValidationError):
        update_draft(draft, {"seller": theirs}, actor=writer)


# The race the row lock closes


def _update_in_thread(pk, expected, name, results, index, start):
    start.wait(timeout=30)
    try:
        results[index] = update_draft(pk, {"buyer_name": name}, expected_updated_at=expected)
    except Exception as exc:  # noqa: BLE001 - recorded and asserted by the test
        results[index] = exc
    finally:
        connections.close_all()


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_two_writers_from_the_same_version_cannot_both_win(invoice, monkeypatch):
    """Both read the same version. Without the lock both would pass the check."""
    original = XRechnungInvoice.full_clean

    def slow_full_clean(self, *args, **kwargs):
        # Hold the window between the check and the write open, so an unlocked
        # implementation would let the second writer through every time.
        time.sleep(0.5)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(XRechnungInvoice, "full_clean", slow_full_clean)
    read = invoice.updated_at
    results = [None, None]
    start = threading.Barrier(2)
    threads = [
        threading.Thread(
            target=_update_in_thread,
            args=(invoice.pk, read, name, results, index, start),
        )
        for index, name in enumerate(("First", "Second"))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive(), "update deadlocked"

    winners = [r for r in results if isinstance(r, XRechnungInvoice)]
    losers = [r for r in results if isinstance(r, StaleDraft)]
    assert (len(winners), len(losers)) == (1, 1), results
    invoice.refresh_from_db()
    assert invoice.buyer_name == winners[0].buyer_name
