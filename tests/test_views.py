import pytest
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


def url(name, invoice=None):
    return reverse(
        "django_xrechnung:" + name, kwargs={"pk": invoice.pk} if invoice else {}
    )


@pytest.mark.parametrize(
    "name",
    ["invoice_detail", "api_invoice_detail", "api_invoice_xml", "api_invoice_pdf"],
)
def test_anonymous_cannot_read_invoice(client, invoice, name):
    response = client.get(url(name, invoice))
    assert response.status_code == (302 if name == "invoice_detail" else 401)
    assert invoice.supplier_name not in response.content.decode()


def test_anonymous_lists_protected(client):
    assert client.get(url("invoice_list")).status_code == 302
    assert client.get(url("api_invoice_list")).status_code == 401


@pytest.mark.parametrize(
    "name",
    [
        "invoice_detail",
        "api_invoice_detail",
        "api_invoice_xml",
        "api_invoice_pdf",
        "invoice_finalize",
    ],
)
def test_other_owner_cannot_access(client, accountant, invoice_factory, name):
    invoice = invoice_factory()  # Unassigned: only manage-all users have access.
    client.force_login(accountant)
    method = client.post if name == "invoice_finalize" else client.get
    assert method(url(name, invoice)).status_code == 404


def test_login_without_permission_is_insufficient(client, django_user_model, invoice):
    user = django_user_model.objects.create_user("outsider")
    client.force_login(user)
    assert client.get(url("api_invoice_xml", invoice)).status_code == 403
    assert client.get(url("invoice_detail", invoice)).status_code == 403


def test_lists_only_contain_owned_invoices(
    client, accountant, invoice, invoice_factory
):
    other = invoice_factory()
    client.force_login(accountant)
    response = client.get(url("api_invoice_list"))
    assert [item["id"] for item in response.json()["invoices"]] == [invoice.pk]
    response = client.get(url("invoice_list"))
    assert invoice.invoice_number in response.content.decode()
    assert other.invoice_number not in response.content.decode()
    assert "no-store" in response["Cache-Control"]
    response = client.get(url("invoice_list"), {"start_date": "not-a-date"})
    assert response.status_code == 200
    assert invoice.invoice_number not in response.content.decode()


def test_manage_all_permission_grants_shared_access(
    client, accountant, invoice_factory
):
    invoice = invoice_factory()
    accountant.user_permissions.add(
        Permission.objects.get(codename="manage_all_invoices")
    )
    client.force_login(accountant)
    assert client.get(url("invoice_detail", invoice)).status_code == 200


def test_draft_downloads_rejected(client, accountant, invoice):
    client.force_login(accountant)
    for name in ["api_invoice_xml", "api_invoice_pdf"]:
        assert client.get(url(name, invoice)).status_code == 409


def test_finalize_and_both_downloads(client, accountant, invoice, monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    client.force_login(accountant)
    assert client.get(url("invoice_finalize", invoice)).status_code == 405
    assert client.post(url("invoice_finalize", invoice)).status_code == 302
    invoice.refresh_from_db()
    for name, content, mime in [
        ("api_invoice_xml", invoice.xml_content.encode(), "application/xml"),
        ("api_invoice_pdf", bytes(invoice.pdf_content), "application/pdf"),
    ]:
        response = client.get(url(name, invoice))
        assert response.status_code == 200
        # Streamed from storage rather than buffered into the response.
        assert response.streaming
        assert b"".join(response.streaming_content) == content
        assert response["Content-Type"] == mime
        assert response["Content-Disposition"].startswith("attachment;")
    content = client.get(url("invoice_detail", invoice)).content.decode()
    assert "Download PDF" in content and "Download XML" in content
    assert "Validate and finalize" not in content


def test_finalize_requires_permission_and_csrf(client, accountant, invoice):
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(accountant)
    assert csrf_client.post(url("invoice_finalize", invoice)).status_code == 403
    accountant.user_permissions.remove(
        Permission.objects.get(codename="finalize_xrechnunginvoice")
    )
    client.force_login(accountant)
    assert client.post(url("invoice_finalize", invoice)).status_code == 403


def test_invalid_invoice_errors_visible(client, accountant, invoice):
    invoice.buyer_reference = ""
    invoice.save()
    client.force_login(accountant)
    response = client.post(url("invoice_finalize", invoice))
    assert response.status_code == 422
    assert "buyer_reference" in response.content.decode()


def test_unconfigured_validator_is_unavailable(client, accountant, invoice, settings):
    settings.DJANGO_XRECHNUNG = {}
    client.force_login(accountant)
    response = client.post(url("invoice_finalize", invoice))
    assert response.status_code == 503
    invoice.refresh_from_db()
    assert invoice.status == "draft"


def test_pagination_links_keep_the_active_filters(
    client, accountant, invoice_factory, settings
):
    settings.DJANGO_XRECHNUNG = {"PAGINATION_SIZE": 1}
    for number in range(3):
        invoice_factory(owner=accountant, invoice_number=f"PAGED-{number}")
    client.force_login(accountant)
    response = client.get(
        url("invoice_list"), {"supplier": "Müller", "start_date": "2026-01-01"}
    )
    body = response.content.decode()
    assert response.status_code == 200
    assert 'href="?page=2"' not in body
    for page in (2, 3):
        assert f"supplier=M%C3%BCller&amp;start_date=2026-01-01&amp;page={page}" in body


def test_the_list_api_is_paginated_like_the_html_list(
    client, accountant, invoice_factory, settings
):
    """One response must not grow with the number of invoices ever issued."""
    settings.DJANGO_XRECHNUNG = {"PAGINATION_SIZE": 3}
    invoices = [invoice_factory(owner=accountant) for _ in range(7)]
    client.force_login(accountant)

    first = client.get(url("api_invoice_list")).json()
    assert len(first["invoices"]) == 3
    assert (first["count"], first["page"], first["pages"], first["page_size"]) == (
        7,
        1,
        3,
        3,
    )

    last = client.get(url("api_invoice_list"), {"page": 3}).json()
    assert len(last["invoices"]) == 1
    seen = set()
    for page in range(1, 4):
        body = client.get(url("api_invoice_list"), {"page": page}).json()
        seen.update(item["id"] for item in body["invoices"])
    assert seen == {i.pk for i in invoices}

    assert client.get(url("api_invoice_list"), {"page": 99}).status_code == 404
    assert client.get(url("api_invoice_list"), {"page": "abc"}).status_code == 404
    assert len(client.get(url("api_invoice_list"), {"page_size": "5"}).json()["invoices"]) == 5
    # Clamped, not obeyed blindly.
    assert client.get(url("api_invoice_list"), {"page_size": "0"}).json()["page_size"] == 1


def test_the_list_api_does_not_query_once_per_adjustment(
    client, accountant, invoice_factory, monkeypatch, django_assert_max_num_queries
):
    from datetime import date

    from django_xrechnung.services import create_adjustment, finalize_invoice
    from tests.validation_helpers import accepted_validation

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    for index in range(3):
        source = invoice_factory(owner=accountant)
        finalize_invoice(source)
        create_adjustment(
            source,
            invoice_number=f"CN-{index}",
            invoice_date=date(2026, 9, 10),
            invoice_type="381",
            adjustment_reason="Storniert",
        )
    client.force_login(accountant)
    # Session, user, count, page: the preceding invoices come with the page, not
    # one query each.
    with django_assert_max_num_queries(6):
        body = client.get(url("api_invoice_list"), {"page_size": "50"}).json()
    assert sum(1 for item in body["invoices"] if item["preceding_invoice"]) == 3
