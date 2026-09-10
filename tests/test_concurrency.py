"""Concurrent finalization over independent database connections.

These tests need real row locking and one connection per thread, so they run only
on PostgreSQL; conftest skips them on SQLite. They protect the row lock in
``finalize_invoice`` against a second caller finalizing the same invoice twice.
"""

import threading

import pytest
from django.db import connections

from django_xrechnung.config import config
from django_xrechnung.models import XRechnungInvoice
from django_xrechnung.services import finalize_invoice

pytestmark = [pytest.mark.concurrency, pytest.mark.kosit]


def _finalize_in_thread(pk, results, index, start):
    """Finalize on this thread's own connection and record the outcome."""
    start.wait(timeout=30)
    try:
        invoice = XRechnungInvoice.objects.get(pk=pk)
        results[index] = finalize_invoice(invoice)
    except Exception as exc:  # noqa: BLE001 - recorded and re-raised by the test
        results[index] = exc
    finally:
        connections.close_all()


@pytest.mark.django_db(transaction=True)
def test_concurrent_finalization_stores_one_set_of_artifacts(invoice):
    """Two threads finalizing the same draft produce a single finalized document."""
    results = [None, None]
    start = threading.Barrier(2)
    threads = [
        threading.Thread(
            target=_finalize_in_thread, args=(invoice.pk, results, index, start)
        )
        for index in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=int(config.get("VALIDATOR_TIMEOUT")) + 60)
        assert not thread.is_alive(), "finalization deadlocked"

    for outcome in results:
        assert not isinstance(outcome, Exception), outcome

    stored = XRechnungInvoice.objects.get(pk=invoice.pk)
    assert stored.status == XRechnungInvoice.Status.FINALIZED
    # Both callers observe the same stored artifacts, not two separate runs.
    assert results[0].xml_content == results[1].xml_content == stored.xml_content
    assert results[0].finalized_at == results[1].finalized_at == stored.finalized_at
    assert results[0].validation_report == stored.validation_report
    assert bytes(stored.pdf_content).startswith(b"%PDF")


@pytest.mark.django_db(transaction=True)
def test_concurrent_finalization_of_distinct_invoices_keeps_documents_separate(
    invoice_factory, accountant
):
    """Independent invoices finalized at the same time do not share artifacts."""
    first = invoice_factory(owner=accountant, invoice_number="CONC-0001")
    second = invoice_factory(owner=accountant, invoice_number="CONC-0002")
    results = [None, None]
    start = threading.Barrier(2)
    threads = [
        threading.Thread(target=_finalize_in_thread, args=(pk, results, index, start))
        for index, pk in enumerate((first.pk, second.pk))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=int(config.get("VALIDATOR_TIMEOUT")) + 60)
        assert not thread.is_alive(), "finalization deadlocked"

    for outcome in results:
        assert not isinstance(outcome, Exception), outcome

    assert results[0].xml_content != results[1].xml_content
    assert "CONC-0001" in results[0].xml_content
    assert "CONC-0002" in results[1].xml_content
    for stored in XRechnungInvoice.objects.filter(pk__in=(first.pk, second.pk)):
        assert stored.status == XRechnungInvoice.Status.FINALIZED
        assert stored.validation_report
