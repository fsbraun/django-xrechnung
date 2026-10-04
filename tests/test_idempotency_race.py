"""Two identical requests with one Idempotency-Key, at the same time.

PostgreSQL only, like the other concurrency tests: it needs real row locking
and a connection per thread.
"""

import json
import threading
import time

import pytest
from django.db import connections
from django.test import Client
from django.urls import reverse

from django_xrechnung import services
from django_xrechnung.models import XRechnungInvoice
from tests.test_api_write import DRAFT, api_user
from tests.validation_helpers import accepted_validation

pytestmark = [pytest.mark.concurrency, pytest.mark.django_db(transaction=True)]


def _post_in_thread(user, url, body, results, index, start):
    client = Client()
    client.force_login(user)
    start.wait(timeout=30)
    try:
        results[index] = client.post(
            url, json.dumps(body), content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="same-key",
        )
    finally:
        connections.close_all()


def race(monkeypatch, name, user, url, body):
    """Both requests pass any early check before either has committed."""
    original = getattr(services, name)

    def slow(*args, **kwargs):
        time.sleep(0.5)
        return original(*args, **kwargs)

    monkeypatch.setattr(services, name, slow)
    results = [None, None]
    start = threading.Barrier(2)
    threads = [
        threading.Thread(target=_post_in_thread, args=(user, url, body, results, i, start))
        for i in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive(), "request deadlocked"
    return results


def test_concurrent_adjustments_with_one_key_create_one_draft(
    django_user_model, invoice_factory, monkeypatch
):
    monkeypatch.setattr("django_xrechnung.validation.validate_generated", accepted_validation)
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *a, **k: b"pdf")
    user = api_user(django_user_model, "writer", finalize=True)
    issued = services.finalize_invoice(invoice_factory(owner=user))
    body = {
        "invoice_number": "",  # no unique number to collide on
        "invoice_date": "2026-09-10",
        "invoice_type": "384",
        "adjustment_reason": "Korrektur",
    }
    url = reverse("django_xrechnung:api_invoice_adjust", args=[issued.pk])
    results = race(monkeypatch, "create_adjustment", user, url, body)
    assert sorted(r.status_code for r in results) == [200, 201], [r.content for r in results]
    assert results[0].json()["id"] == results[1].json()["id"]
    assert XRechnungInvoice.objects.filter(preceding_invoice=issued).count() == 1


def test_concurrent_creations_with_one_key_create_one_draft(django_user_model, monkeypatch):
    user = api_user(django_user_model, "writer")
    body = {**DRAFT, "invoice_number": ""}
    url = reverse("django_xrechnung:api_invoice_create")
    results = race(monkeypatch, "create_draft", user, url, body)
    assert sorted(r.status_code for r in results) == [200, 201], [r.content for r in results]
    assert results[0].json()["id"] == results[1].json()["id"]
    assert XRechnungInvoice.objects.count() == 1
