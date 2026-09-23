"""Invoice number series, counters and atomic allocation (F-5.3, plan 9A.2).

Gap-free is a claim about *committed* invoices: an attempt that fails rolls its
number back and never spends it, while an issued invoice keeps its number for good.
The concurrency tests need real row locking and so run on PostgreSQL only; conftest
skips them elsewhere rather than letting them pass vacuously on SQLite.
"""

import threading
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import connections

from django_xrechnung.models import (
    InvoiceNumberCounter,
    InvoiceNumberSeries,
    SellerProfile,
    XRechnungInvoice,
)
from django_xrechnung.numbering import allocate_number, series_for
from django_xrechnung.services import finalize_invoice
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


@pytest.fixture
def seller(db):
    return SellerProfile.objects.create(name="Müller GmbH", supplier_name="Müller GmbH")


@pytest.fixture
def series(seller):
    return InvoiceNumberSeries.objects.create(
        seller=seller, code="RE", pattern="{code}-{year}-{counter:04d}", is_default=True
    )


@pytest.fixture
def accepted(monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )


# --- the pattern -----------------------------------------------------------


def test_numbers_follow_the_pattern(series):
    assert series.format_number(7, 2026) == "RE-2026-0007"


def test_a_pattern_without_a_counter_is_refused(seller):
    bad = InvoiceNumberSeries(seller=seller, code="X", pattern="{code}-{year}")
    with pytest.raises(ValidationError) as exc:
        bad.full_clean()
    assert "pattern" in exc.value.message_dict


def test_a_yearly_series_without_the_year_is_refused(seller):
    """Otherwise January restarts the counter and reissues last year's numbers."""
    bad = InvoiceNumberSeries(
        seller=seller, code="X", pattern="{code}-{counter:04d}", resets_yearly=True
    )
    with pytest.raises(ValidationError) as exc:
        bad.full_clean()
    assert "repeat last year" in " ".join(exc.value.message_dict["pattern"])


def test_a_continuous_series_with_a_year_is_refused(seller):
    bad = InvoiceNumberSeries(
        seller=seller, code="X", pattern="{code}-{year}-{counter:04d}",
        resets_yearly=False,
    )
    with pytest.raises(ValidationError):
        bad.full_clean()


def test_one_default_series_per_seller(seller, series):
    from django.db.utils import IntegrityError

    with pytest.raises(IntegrityError):
        InvoiceNumberSeries.objects.create(
            seller=seller, code="ZWEIT", is_default=True
        )


# --- allocation ------------------------------------------------------------


def test_numbers_run_consecutively(series):
    using = "default"
    numbers = [allocate_number(series, date(2026, 5, 1), using) for _ in range(3)]
    assert numbers == ["RE-2026-0001", "RE-2026-0002", "RE-2026-0003"]


def test_the_counter_restarts_each_year(series):
    using = "default"
    assert allocate_number(series, date(2026, 12, 31), using) == "RE-2026-0001"
    assert allocate_number(series, date(2027, 1, 1), using) == "RE-2027-0001"
    # ...and the old year continues where it left off, for a late correction.
    assert allocate_number(series, date(2026, 12, 31), using) == "RE-2026-0002"


def test_a_continuous_series_ignores_the_year(seller):
    run = InvoiceNumberSeries.objects.create(
        seller=seller, code="LAUF", pattern="{code}-{counter:05d}", resets_yearly=False
    )
    assert allocate_number(run, date(2026, 12, 31), "default") == "LAUF-00001"
    assert allocate_number(run, date(2027, 1, 1), "default") == "LAUF-00002"
    assert run.counters.count() == 1


# --- assignment at issuance ------------------------------------------------


def test_an_unnumbered_draft_is_numbered_when_issued(invoice, seller, series, accepted):
    invoice.invoice_number = ""
    invoice.seller = seller
    invoice.save()
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    assert finished.invoice_number == "RE-2026-0001"
    assert finished.series_id == series.pk
    assert finished.invoice_number in finished.xml_content


def test_a_supplied_number_is_kept_and_spends_nothing(invoice, seller, series, accepted):
    invoice.seller = seller
    invoice.invoice_number = "HAND-7"
    invoice.save()
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    assert finished.invoice_number == "HAND-7"
    # The counter is untouched, so hand-numbering cannot leave a hole in a series.
    assert not InvoiceNumberCounter.objects.filter(series=series).exists()


def test_a_draft_with_neither_number_nor_series_is_reported(invoice):
    invoice.invoice_number = ""
    invoice.save()
    invoice.refresh_from_db()
    from django_xrechnung.services import validate_invoice

    with pytest.raises(ValidationError) as exc:
        validate_invoice(invoice, list(invoice.line_items.all()))
    assert "invoice_number" in exc.value.message_dict


def test_repeat_finalization_returns_the_original_number(
    invoice, seller, series, accepted
):
    invoice.invoice_number = ""
    invoice.seller = seller
    invoice.save()
    invoice.refresh_from_db()
    first = finalize_invoice(invoice)
    again = finalize_invoice(XRechnungInvoice.objects.get(pk=invoice.pk))
    assert first.invoice_number == again.invoice_number == "RE-2026-0001"
    # Issuing twice must not advance the counter twice.
    assert InvoiceNumberCounter.objects.get(series=series).next_value == 2


def test_series_for_prefers_an_explicit_series(invoice, seller, series):
    other = InvoiceNumberSeries.objects.create(seller=seller, code="SONDER")
    invoice.seller = seller
    invoice.series = other
    invoice.save()
    assert series_for(invoice).pk == other.pk


# --- failure does not spend a number ---------------------------------------


def test_a_failed_issuance_releases_its_number(invoice, seller, series, monkeypatch):
    """The whole reason allocation sits inside the transaction."""
    invoice.invoice_number = ""
    invoice.seller = seller
    invoice.save()
    invoice.refresh_from_db()

    def explode(*args, **kwargs):
        raise RuntimeError("renderer unavailable")

    monkeypatch.setattr("django_xrechnung.services.render_pdf", explode, raising=False)
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", explode)
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    with pytest.raises(RuntimeError, match="renderer unavailable"):
        finalize_invoice(invoice)

    invoice.refresh_from_db()
    assert invoice.status == "draft"
    assert invoice.invoice_number == ""
    # Nothing was spent, so the next invoice still gets 0001.
    assert not InvoiceNumberCounter.objects.filter(
        series=series, next_value__gt=1
    ).exists()


def test_the_next_invoice_takes_the_number_a_failure_released(
    invoice, invoice_factory, seller, series, monkeypatch
):
    invoice.invoice_number = ""
    invoice.seller = seller
    invoice.save()
    invoice.refresh_from_db()

    def explode(*args, **kwargs):
        raise RuntimeError("renderer unavailable")

    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", explode)
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    with pytest.raises(RuntimeError, match="renderer unavailable"):
        finalize_invoice(invoice)
    monkeypatch.undo()
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )

    second = invoice_factory(invoice_number="", seller=seller)
    second.refresh_from_db()
    assert finalize_invoice(second).invoice_number == "RE-2026-0001"


# --- identity --------------------------------------------------------------


def test_two_sellers_may_use_the_same_number(invoice_factory, seller, series):
    other_seller = SellerProfile.objects.create(name="Zweite", supplier_name="Zweite")
    other_series = InvoiceNumberSeries.objects.create(
        seller=other_seller, code="RE", is_default=True
    )
    first = invoice_factory(invoice_number="RE-2026-0001", series=series, seller=seller)
    second = invoice_factory(
        invoice_number="RE-2026-0001", series=other_series, seller=other_seller
    )
    assert first.invoice_number == second.invoice_number


def test_one_series_still_refuses_a_duplicate(invoice_factory, seller, series):
    from django.db import transaction
    from django.db.utils import IntegrityError

    invoice_factory(invoice_number="RE-2026-0001", series=series, seller=seller)
    with transaction.atomic(), pytest.raises(IntegrityError):
        invoice_factory(invoice_number="RE-2026-0001", series=series, seller=seller)


def test_invoices_without_a_series_keep_global_uniqueness(invoice_factory):
    """The guarantee numbers had before series existed, deliberately preserved."""
    from django.db import transaction
    from django.db.utils import IntegrityError

    invoice_factory(invoice_number="GLOBAL-1")
    with transaction.atomic(), pytest.raises(IntegrityError):
        invoice_factory(invoice_number="GLOBAL-1")


# --- concurrency, on PostgreSQL only ---------------------------------------


def _finalize_in_thread(pk, results, index, start):
    start.wait(timeout=30)
    try:
        results[index] = finalize_invoice(XRechnungInvoice.objects.get(pk=pk))
    except Exception as exc:  # noqa: BLE001 - recorded and asserted by the test
        results[index] = exc
    finally:
        connections.close_all()


def _issue_concurrently(invoices):
    results = [None] * len(invoices)
    start = threading.Barrier(len(invoices))
    threads = [
        threading.Thread(target=_finalize_in_thread, args=(inv.pk, results, i, start))
        for i, inv in enumerate(invoices)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
        assert not thread.is_alive(), "allocation deadlocked"
    return results


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_issuance_in_one_series_has_no_gaps_or_repeats(
    invoice_factory, django_user_model, monkeypatch
):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    seller = SellerProfile.objects.create(name="Müller GmbH", supplier_name="Müller GmbH")
    series = InvoiceNumberSeries.objects.create(
        seller=seller, code="RE", is_default=True
    )
    invoices = [
        invoice_factory(invoice_number="", seller=seller) for _ in range(4)
    ]
    results = _issue_concurrently(invoices)

    for outcome in results:
        assert not isinstance(outcome, Exception), outcome
    numbers = sorted(r.invoice_number for r in results)
    assert numbers == [
        "RE-2026-0001", "RE-2026-0002", "RE-2026-0003", "RE-2026-0004",
    ], "committed numbers must be consecutive and distinct"
    assert InvoiceNumberCounter.objects.get(series=series).next_value == 5


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_two_sellers_issue_independently(invoice_factory, monkeypatch):
    """Separate sellers must not serialise behind each other's counter."""
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    sellers, invoices = [], []
    for name in ("Erste", "Zweite"):
        seller = SellerProfile.objects.create(name=name, supplier_name=name)
        InvoiceNumberSeries.objects.create(seller=seller, code="RE", is_default=True)
        sellers.append(seller)
        invoices += [invoice_factory(invoice_number="", seller=seller) for _ in range(2)]

    results = _issue_concurrently(invoices)
    for outcome in results:
        assert not isinstance(outcome, Exception), outcome

    for seller in sellers:
        issued = sorted(
            XRechnungInvoice.objects.filter(seller=seller).values_list(
                "invoice_number", flat=True
            )
        )
        assert issued == ["RE-2026-0001", "RE-2026-0002"], seller.name


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_a_failure_among_concurrent_issuers_leaves_no_gap(
    invoice_factory, monkeypatch
):
    """One thread fails; the committed numbers must still be consecutive."""
    seller = SellerProfile.objects.create(name="Müller GmbH", supplier_name="Müller GmbH")
    InvoiceNumberSeries.objects.create(seller=seller, code="RE", is_default=True)
    invoices = [invoice_factory(invoice_number="", seller=seller) for _ in range(3)]
    doomed = invoices[1].pk

    real = accepted_validation

    def sometimes(xml, **kwargs):
        # Fails for one specific invoice, whichever order the threads arrive in.
        import re as _re

        if _re.search(rb"<cbc:ID>RE-", xml) and b"DOOMED" in xml:
            raise RuntimeError("validator unavailable")
        return real(xml, **kwargs)

    invoices[1].buyer_reference = "DOOMED"
    invoices[1].save()
    monkeypatch.setattr("django_xrechnung.validation.validate_generated", sometimes)

    results = _issue_concurrently(invoices)
    failures = [r for r in results if isinstance(r, Exception)]
    assert len(failures) == 1, results

    issued = sorted(
        XRechnungInvoice.objects.filter(status="finalized").values_list(
            "invoice_number", flat=True
        )
    )
    assert issued == ["RE-2026-0001", "RE-2026-0002"], "no gap from the failed attempt"
    XRechnungInvoice.objects.get(pk=doomed).refresh_from_db()
    assert XRechnungInvoice.objects.get(pk=doomed).invoice_number == ""
