"""Filling invoices from a host's own models (F-5.6, plan 9B).

The example host here is a plain Python class, not a patched app module: the plan
requires that a host can do this through the public adapter without reaching into
django_xrechnung, and a test that monkeypatched anything would not demonstrate it.
"""

from dataclasses import dataclass
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from django_xrechnung.line_sources import (
    SourceAllowance,
    SourceLine,
    materialize_lines,
)
from django_xrechnung.models import SellerProfile, XRechnungLineItem
from django_xrechnung.services import finalize_invoice
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


# --- an example host, owning its own data ----------------------------------


@dataclass
class HostOrderLine:
    sku: str
    label: str
    hours: Decimal
    rate: Decimal
    revision: int = 1


class HostOrder:
    """What a host project's own order model might look like."""

    def __init__(self, reference, lines):
        self.reference = reference
        self.lines = lines

    def get_invoice_lines(self):
        for line in self.lines:
            yield SourceLine(
                description=line.label,
                quantity=line.hours,
                unit_price=line.rate,
                unit_code="HUR",
                source_id=f"{self.reference}:{line.sku}",
                source_version=str(line.revision),
            )


@pytest.fixture
def order():
    return HostOrder(
        "ORD-99",
        [
            HostOrderLine("A-1", "Beratung", Decimal("2"), Decimal("50")),
            HostOrderLine("A-2", "Umsetzung", Decimal("3"), Decimal("80")),
        ],
    )


@pytest.fixture
def accepted(monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )


@pytest.fixture
def empty_invoice(invoice):
    """The shared fixture ships one line; a source fills an invoice from scratch."""
    invoice.line_items.all().delete()
    invoice.refresh_from_db()
    return invoice


# --- materializing ---------------------------------------------------------


def test_a_host_order_fills_an_invoice(empty_invoice, order):
    created = materialize_lines(empty_invoice, order, source_type="shop.Order")
    assert [line.description for line in created] == ["Beratung", "Umsetzung"]
    assert [line.position for line in created] == [1, 2]
    empty_invoice.refresh_from_db()
    # 2 x 50 + 3 x 80
    assert empty_invoice.net_amount == Decimal("340.00")


def test_each_line_records_where_it_came_from(empty_invoice, order):
    materialize_lines(empty_invoice, order, source_type="shop.Order")
    line = empty_invoice.line_items.get(position=1)
    assert line.source_type == "shop.Order"
    assert line.source_id == "ORD-99:A-1"
    assert line.source_version == "1"


def test_a_plain_iterable_of_source_lines_works_too(empty_invoice):
    materialize_lines(
        empty_invoice,
        [SourceLine(description="Einzelposten", unit_price=Decimal("10"))],
    )
    assert empty_invoice.line_items.get().description == "Einzelposten"


def test_allowances_come_across_with_the_line(empty_invoice):
    materialize_lines(
        empty_invoice,
        [
            SourceLine(
                description="Mit Rabatt",
                unit_price=Decimal("100"),
                allowance_charges=(
                    SourceAllowance(amount=Decimal("10"), reason="Treuerabatt"),
                ),
            )
        ],
    )
    empty_invoice.refresh_from_db()
    assert empty_invoice.net_amount == Decimal("90.00")
    assert (
        empty_invoice.line_items.get().allowance_charges.get().reason == "Treuerabatt"
    )


# --- isolation from the host -----------------------------------------------


def test_provenance_is_plain_data_not_a_relation():
    """The structural guarantee the isolation below rests on.

    A test that edits an in-memory host object would pass even if provenance were
    a foreign key. This one would not: a relation to a host model is exactly what
    would let an issued invoice change when that model does, and it is the
    "improvement" someone might later reach for.
    """
    for name in ("source_type", "source_id", "source_version"):
        field = XRechnungLineItem._meta.get_field(name)
        assert not field.is_relation, f"{name} must stay plain data, not a relation"
        assert field.blank, f"{name} must be optional for lines with no host source"


def test_changing_the_host_order_does_not_change_an_issued_invoice(
    empty_invoice, order, accepted
):
    materialize_lines(empty_invoice, order, source_type="shop.Order")
    finished = finalize_invoice(empty_invoice)
    issued_xml = finished.xml_content
    issued_total = finished.total_amount

    # The host edits the order after the invoice went out.
    order.lines[0].label = "Ganz andere Leistung"
    order.lines[0].rate = Decimal("999")
    order.lines[0].revision = 2

    finished.refresh_from_db()
    assert finished.total_amount == issued_total
    assert finished.xml_content == issued_xml
    assert finished.line_items.get(position=1).description == "Beratung"
    # The provenance still records which revision was billed.
    assert finished.line_items.get(position=1).source_version == "1"


def test_changing_the_host_order_does_not_change_a_draft_either(empty_invoice, order):
    materialize_lines(empty_invoice, order, source_type="shop.Order")
    order.lines[0].rate = Decimal("999")
    empty_invoice.refresh_from_db()
    assert empty_invoice.net_amount == Decimal("340.00")


# --- refusals --------------------------------------------------------------


def test_filling_an_invoice_that_already_has_lines_is_refused(invoice, order):
    with pytest.raises(ValidationError, match="already has lines"):
        materialize_lines(invoice, order)


def test_replace_rebuilds_the_lines(invoice, order):
    materialize_lines(invoice, order, source_type="shop.Order", replace=True)
    invoice.refresh_from_db()
    assert invoice.line_items.count() == 2
    assert invoice.net_amount == Decimal("340.00")


def test_a_finalized_invoice_cannot_be_refilled(invoice, order, accepted):
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    with pytest.raises(ValidationError, match="Finalized"):
        materialize_lines(invoice, order, replace=True)


def test_an_empty_source_is_refused(empty_invoice):
    with pytest.raises(ValidationError, match="no lines"):
        materialize_lines(empty_invoice, [])


def test_a_source_yielding_the_wrong_type_is_refused(empty_invoice):
    with pytest.raises(ValidationError, match="SourceLine"):
        materialize_lines(empty_invoice, [{"description": "nope"}])


def test_something_that_is_not_a_source_at_all_is_refused(empty_invoice):
    with pytest.raises(ValidationError, match="iterable"):
        materialize_lines(empty_invoice, object())


def test_a_failed_materialization_leaves_no_partial_lines(empty_invoice):
    """One bad line must not leave the earlier ones behind."""
    good = SourceLine(description="Gut", unit_price=Decimal("10"))
    bad = SourceLine(description="", unit_price=Decimal("10"))  # blank description
    with pytest.raises(ValidationError):
        materialize_lines(empty_invoice, [good, bad])
    empty_invoice.refresh_from_db()
    assert empty_invoice.line_items.count() == 0


def test_a_failed_replace_does_not_lose_the_original_lines(invoice):
    """Rolling back must restore what replace=True had already deleted."""
    before = list(invoice.line_items.values_list("description", flat=True))
    bad = SourceLine(description="", unit_price=Decimal("10"))
    with pytest.raises(ValidationError):
        materialize_lines(invoice, [bad], replace=True)
    invoice.refresh_from_db()
    assert list(invoice.line_items.values_list("description", flat=True)) == before


# --- the plan's "done when": two sellers, through the public adapter --------


def test_a_host_issues_for_two_sellers_through_the_adapter(
    invoice_factory, order, accepted
):
    from django_xrechnung.models import InvoiceNumberSeries

    issued = []
    for name in ("Erste GmbH", "Zweite GmbH"):
        seller = SellerProfile.objects.create(name=name, supplier_name=name)
        InvoiceNumberSeries.objects.create(seller=seller, code="RE", is_default=True)
        draft = invoice_factory(invoice_number="", seller=seller)
        draft.line_items.all().delete()
        draft.refresh_from_db()
        materialize_lines(draft, order, source_type="shop.Order")
        issued.append(finalize_invoice(draft))

    # Each seller numbers independently, which is why numbers repeat here.
    assert [inv.invoice_number for inv in issued] == ["RE-2026-0001", "RE-2026-0001"]
    assert issued[0].seller.name != issued[1].seller.name
    for inv in issued:
        assert inv.line_items.first().source_id == "ORD-99:A-1"


def test_provenance_survives_an_adjustment(invoice_factory, order, accepted):
    """A credit note restates the original, so it restates where it came from."""
    from django_xrechnung.services import create_adjustment

    draft = invoice_factory(invoice_number="SRC-1")
    draft.line_items.all().delete()
    draft.refresh_from_db()
    materialize_lines(draft, order, source_type="shop.Order")
    finalize_invoice(draft)
    draft.refresh_from_db()

    credit = create_adjustment(
        draft,
        invoice_number="SRC-1-C",
        invoice_date=draft.invoice_date,
        invoice_type="381",
        adjustment_reason="Storno",
    )
    assert credit.line_items.get(position=1).source_id == "ORD-99:A-1"


def test_line_items_remain_ordinary_lines(empty_invoice, order):
    """Nothing downstream should need to know a line came from a source."""
    materialize_lines(empty_invoice, order, source_type="shop.Order")
    line = empty_invoice.line_items.first()
    assert isinstance(line, XRechnungLineItem)
    line.quantity = Decimal("5")
    line.save()
    empty_invoice.refresh_from_db()
    assert empty_invoice.net_amount == Decimal("490.00")


@pytest.mark.kosit
def test_kosit_accepts_an_invoice_filled_from_a_host(empty_invoice, order):
    materialize_lines(empty_invoice, order, source_type="shop.Order")
    finished = finalize_invoice(empty_invoice)
    assert finished.status == "finalized"
    assert "Beratung" in finished.xml_content
