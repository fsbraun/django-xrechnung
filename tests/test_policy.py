"""The access policy: named actions, and the references a user may use."""

import re
from pathlib import Path

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError

import django_xrechnung
from django_xrechnung import policy
from django_xrechnung.models import SellerMembership, SellerProfile

pytestmark = pytest.mark.django_db


def perms(*codenames):
    return tuple(f"django_xrechnung.{name}" for name in codenames)


def test_actions_name_exactly_these_permissions():
    """Pinned, because every adapter now reads them from here."""
    assert policy.VIEW == perms("view_xrechnunginvoice")
    assert policy.CREATE == perms("view_xrechnunginvoice", "add_xrechnunginvoice")
    assert policy.EDIT == perms("view_xrechnunginvoice", "change_xrechnunginvoice")
    assert policy.FINALIZE == perms(
        "view_xrechnunginvoice", "change_xrechnunginvoice", "finalize_xrechnunginvoice"
    )
    assert set(policy.ADJUST) == set(
        perms(
            "view_xrechnunginvoice",
            "add_xrechnunginvoice",
            "change_xrechnunginvoice",
            "add_xrechnunglineitem",
            "change_xrechnunglineitem",
        )
    )


def user_with(django_user_model, *action, name="u"):
    user = django_user_model.objects.create_user(username=name, password="x")
    codenames = [permission.split(".")[1] for permission in action]
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return django_user_model.objects.get(pk=user.pk)


def test_allowed_needs_every_permission_and_an_active_user(django_user_model):
    finisher = user_with(django_user_model, *policy.FINALIZE)
    assert policy.allowed(finisher, policy.FINALIZE)
    assert policy.allowed(finisher, policy.EDIT)
    assert not policy.allowed(finisher, policy.CREATE)
    finisher.is_active = False
    assert not policy.allowed(finisher, policy.FINALIZE)
    assert not policy.allowed(None, policy.VIEW)


def test_require_checks_the_action_and_that_the_invoice_is_visible(
    django_user_model, invoice_factory
):
    owner = user_with(django_user_model, *policy.EDIT, name="owner")
    stranger = user_with(django_user_model, *policy.EDIT, name="stranger")
    invoice = invoice_factory(owner=owner)
    policy.require(owner, policy.EDIT, invoice)
    with pytest.raises(PermissionDenied):
        policy.require(owner, policy.FINALIZE, invoice)
    # Allowed to edit in general, but not this invoice: the same exception.
    with pytest.raises(PermissionDenied):
        policy.require(stranger, policy.EDIT, invoice)


def test_check_references_answers_foreign_missing_and_garbage_alike(django_user_model):
    user = user_with(django_user_model, *policy.EDIT)
    mine = SellerProfile.objects.create(name="Mine")
    theirs = SellerProfile.objects.create(name="Theirs")
    SellerMembership.objects.create(seller=mine, user=user)
    policy.check_references(user, {"seller_id": mine.pk})
    policy.check_references(user, {"seller_id": None})
    answers = []
    for value in (theirs.pk, 999999, "abc"):
        with pytest.raises(ValidationError) as error:
            policy.check_references(user, {"seller_id": value})
        answers.append(error.value.message_dict)
    assert answers[0] == answers[1] == answers[2]
    assert list(answers[0]) == ["seller"]


def test_no_adapter_spells_out_invoice_permissions():
    """New checks go through policy, or the adapters drift apart again."""
    package = Path(django_xrechnung.__file__).parent
    literal = re.compile(
        r"django_xrechnung\.(view|add|change|delete|finalize)_xrechnung|"
        r"django_xrechnung\.manage_all_invoices"
    )
    offenders = [
        f"{path.relative_to(package)}:{number}"
        for path in package.glob("*.py")
        if path.name != "policy.py"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if literal.search(line)
    ]
    assert offenders == []
