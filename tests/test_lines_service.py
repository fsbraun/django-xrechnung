"""replace_lines: a draft's lines replaced as one locked operation."""

import threading
import time
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections
from django.test import Client

from django_xrechnung import line_sources, policy
from django_xrechnung.line_sources import SourceAllowance, SourceLine
from django_xrechnung.models import XRechnungInvoice, XRechnungLineItem
from django_xrechnung.services import StaleDraft, finalize_invoice, replace_lines
from tests.test_admin import admin_url, form_data
from tests.validation_helpers import accepted_validation

NEW = [
    SourceLine(description="Wartung", quantity=Decimal("2"), unit_price=Decimal("30")),
    SourceLine(
        description="Lizenz",
        unit_price=Decimal("100"),
        tax_rate=Decimal("7"),
        allowance_charges=(SourceAllowance(amount=Decimal("10"), reason="Rabatt"),),
    ),
]


def descriptions(invoice):
    return list(
        XRechnungLineItem.objects.filter(invoice_id=invoice.pk)
        .order_by("position")
        .values_list("description", flat=True)
    )


def user_with(django_user_model, name, *actions, staff=False):
    user = django_user_model.objects.create_user(
        username=name, password="x", is_staff=staff
    )
    codenames = {p.split(".")[1] for action in actions for p in action}
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return django_user_model.objects.get(pk=user.pk)


@pytest.mark.django_db
def test_lines_are_replaced_and_totals_follow(invoice):
    updated = replace_lines(invoice, NEW, source_type="shop.Order")
    assert descriptions(invoice) == ["Wartung", "Lizenz"]
    # 60.00 at 19 % plus 90.00 (100 less 10) at 7 %.
    assert (updated.net_amount, updated.tax_amount) == (Decimal("150.00"), Decimal("17.70"))
    assert set(
        XRechnungLineItem.objects.filter(invoice=invoice).values_list("source_type", flat=True)
    ) == {"shop.Order"}


@pytest.mark.django_db
def test_a_stale_replacement_leaves_the_lines_alone(invoice):
    read = invoice.updated_at
    replace_lines(invoice, NEW[:1], expected_updated_at=read)
    with pytest.raises(StaleDraft):
        replace_lines(invoice, NEW, expected_updated_at=read)
    assert descriptions(invoice) == ["Wartung"]


@pytest.mark.django_db
def test_an_empty_replacement_is_refused_and_keeps_the_lines(invoice):
    before = descriptions(invoice)
    with pytest.raises(ValidationError):
        replace_lines(invoice, [])
    assert descriptions(invoice) == before


@pytest.mark.django_db
def test_finalized_lines_cannot_be_replaced(invoice, monkeypatch):
    monkeypatch.setattr("django_xrechnung.validation.validate_generated", accepted_validation)
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *a, **k: b"pdf")
    finalize_invoice(invoice)
    with pytest.raises(ValidationError, match="Finalized"):
        replace_lines(invoice, NEW)


@pytest.mark.django_db
def test_invoice_permissions_are_enough_for_lines(django_user_model, invoice_factory):
    editor = user_with(django_user_model, "editor", policy.EDIT)
    draft = invoice_factory(owner=editor)
    replace_lines(draft, NEW, actor=editor)
    assert descriptions(draft) == ["Wartung", "Lizenz"]


@pytest.mark.django_db
def test_an_actor_cannot_touch_or_probe_invisible_drafts(django_user_model, invoice):
    stranger = user_with(django_user_model, "stranger", policy.EDIT)
    viewer = user_with(django_user_model, "viewer", policy.VIEW)
    before = descriptions(invoice)
    stale = invoice.updated_at - timedelta(seconds=1)
    for target in (invoice, 999999):
        with pytest.raises(PermissionDenied):
            replace_lines(target, NEW, actor=stranger, expected_updated_at=stale)
    with pytest.raises(PermissionDenied):
        replace_lines(invoice, NEW, actor=viewer)
    assert descriptions(invoice) == before


@pytest.mark.django_db
def test_admin_lines_need_only_invoice_permissions(django_user_model, invoice):
    """No line-item permission at all, yet lines can be added with the invoice."""
    clerk = user_with(django_user_model, "clerk", policy.CREATE, policy.EDIT, staff=True)
    assert not clerk.has_perm("django_xrechnung.add_xrechnunglineitem")
    client = Client()
    client.force_login(clerk)
    data = form_data(invoice)
    data["invoice_number"] = "CLERK-1"
    response = client.post(admin_url("add"), data)
    assert response.status_code == 302
    created = XRechnungInvoice.objects.get(invoice_number="CLERK-1")
    assert descriptions(created) == ["Admin service"]


# The race the row lock closes


def _replace_in_thread(pk, expected, lines, results, index, start):
    start.wait(timeout=30)
    try:
        results[index] = replace_lines(pk, lines, expected_updated_at=expected)
    except Exception as exc:  # noqa: BLE001 - recorded and asserted by the test
        results[index] = exc
    finally:
        connections.close_all()


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_two_replacements_from_the_same_version_cannot_both_win(invoice, monkeypatch):
    """Both read the same version. Without the lock both would replace the lines."""
    original = line_sources.materialize_lines

    def slow_materialize(*args, **kwargs):
        # Hold the window between the check and the write open.
        time.sleep(0.5)
        return original(*args, **kwargs)

    monkeypatch.setattr(line_sources, "materialize_lines", slow_materialize)
    read = invoice.updated_at
    results = [None, None]
    start = threading.Barrier(2)
    threads = [
        threading.Thread(
            target=_replace_in_thread,
            args=(invoice.pk, read, lines, results, index, start),
        )
        for index, lines in enumerate((NEW[:1], NEW[1:]))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive(), "replacement deadlocked"

    winners = [r for r in results if isinstance(r, XRechnungInvoice)]
    losers = [r for r in results if isinstance(r, StaleDraft)]
    assert (len(winners), len(losers)) == (1, 1), results
    assert len(descriptions(invoice)) == 1
