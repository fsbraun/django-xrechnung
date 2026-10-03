"""The layering holds: rules decide, services act, models keep their invariants.

Cheap structural checks, so the split cannot erode one convenient import at a time.
"""

import ast
from pathlib import Path

import pytest

import django_xrechnung
from django_xrechnung import rules, services

PACKAGE = Path(django_xrechnung.__file__).parent

# Importable from services before rules existed; integrations rely on them.
REEXPORTED = [
    "CENT",
    "MAX_AMOUNT",
    "Totals",
    "apply_totals",
    "calculate_totals",
    "german_iban",
    "line_adjustments",
    "line_amount",
    "money",
    "validate_invoice",
]

WRITES = {"save", "delete", "update", "create", "bulk_create", "get_or_create", "select_for_update"}


def tree(module):
    return ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8"))


def imported_modules(module):
    for node in ast.walk(tree(module)):
        if isinstance(node, ast.ImportFrom):
            yield ("." * node.level) + (node.module or "")
        elif isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)


@pytest.mark.parametrize("name", REEXPORTED)
def test_services_still_offers_what_moved_to_rules(name):
    assert getattr(services, name) is getattr(rules, name)


@pytest.mark.parametrize("name", ["recalculate_invoice", "recalculate_line"])
def test_services_still_offers_what_moved_to_models(name):
    from django_xrechnung import models

    assert getattr(services, name) is getattr(models, name)


def test_rules_never_write():
    calls = {
        node.func.attr
        for node in ast.walk(tree("rules"))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not calls & WRITES, calls & WRITES
    assert not {"django.db", ".services"} & set(imported_modules("rules"))


def test_models_do_not_depend_on_operations():
    assert ".services" not in set(imported_modules("models"))
