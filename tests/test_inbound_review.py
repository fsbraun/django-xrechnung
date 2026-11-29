import io
import json
from copy import deepcopy
from pathlib import Path

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.urls import reverse
from lxml import etree

from django_xrechnung.inbound import create_inbox, ingest_document
from django_xrechnung.inbound_values import NS, parse_values, reconcile
from django_xrechnung.models import ReceivedDocument, ValidationAttempt

FIXTURES = Path(__file__).parent / "fixtures" / "inbound"
pytestmark = pytest.mark.django_db(transaction=True)


def parsed(name="ubl.xml"):
    return parse_values(
        etree.parse(str(FIXTURES / name)).getroot(),
        "ubl_invoice" if name.startswith("ubl") else "cii",
    )


@pytest.fixture
def receiver(django_user_model):
    user = django_user_model.objects.create_user(username="reviewer", is_staff=True)
    user.user_permissions.add(
        # Everything except the cross-owner grants: this is someone working their
        # own inbox, which is what the scope assertions below are about.
        *Permission.objects.filter(
            content_type__app_label="django_xrechnung"
        ).exclude(codename__in=["manage_all_invoices", "manage_all_inboxes"])
    )
    return user


@pytest.fixture
def inbox(receiver):
    return create_inbox(user=receiver, name="Purchasing")


@pytest.mark.parametrize(
    "name",
    [
        "ubl.xml",
        "ubl-credit.xml",
        "en16931.xml",
        "basic.xml",
        "xrechnung-cii-valid.xml",
    ],
)
def test_supported_values_reconcile(name):
    result = parsed(name)
    assert result["parsing_state"] == result["reconciliation_state"] == "accepted"
    assert result["parsed"]["supplier"]["name"]
    assert result["parsed"]["buyer"]["name"]
    assert result["parsed"]["lines"][0]["quantity"]
    assert result["reconciliation"]["checks"]


def test_broader_profiles_and_tampered_totals():
    assert parsed("minimum.xml")["reconciliation_state"] == "unsupported"
    extended = parsed("extended.xml")
    assert extended["parsed"]["unmodeled"]
    assert extended["reconciliation_state"] == "unsupported"
    result = parsed("rejected-cii.xml")
    assert result["reconciliation_state"] == "rejected"
    check = next(
        c for c in result["reconciliation"]["checks"] if c["field"] == "amounts.due"
    )
    assert check == {
        "field": "amounts.due",
        "asserted": "1.00",
        "expected": "529.87",
        "matches": False,
    }


def test_unknown_fields_repeated_values_and_namespace_spoofing():
    root = etree.parse(str(FIXTURES / "ubl.xml")).getroot()
    unknown = etree.SubElement(root, "{urn:vendor}DiscountAmount")
    unknown.text = "42"
    result = parse_values(root, "ubl_invoice")
    assert result["reconciliation_state"] == "unsupported"
    assert any(v["value"] == "42" for v in result["parsed"]["unmodeled"])
    etree.SubElement(root, "{" + NS["cbc"] + "}ID").text = "other"
    result = parse_values(root, "ubl_invoice")
    assert result["parsing_state"] == "rejected"
    assert any(v["value"] == "other" for v in result["parsed"]["unmodeled"])


@pytest.mark.parametrize(
    "field,value",
    [
        ("price", "NaN"),
        ("price", "1e99"),
        ("price", "1e-99"),
        ("quantity", None),
        ("quantity", "x"),
        ("base_quantity", "100"),
        ("rate", "20"),
        ("category", "Z"),
        ("tax_scheme", "OTHER"),
    ],
)
def test_unsupported_numeric_or_tax_rules(field, value):
    values = parsed()["parsed"]
    values["lines"][0][field] = value
    assert reconcile(values)[0] == "unsupported"


@pytest.mark.parametrize("field", ["allowance", "charge", "prepaid", "rounding"])
def test_unsupported_adjustments(field):
    values = parsed()["parsed"]
    values["amounts"][field] = "1.00"
    state, details = reconcile(values)
    assert state == "unsupported" and "unsupported adjustments" in details["reason"]


def test_tax_groups_and_document_restrictions():
    base = parsed()["parsed"]
    for field, value in [
        ("type", "999"),
        ("currency", "USD"),
        ("currencies", ["USD"]),
        ("lines", []),
        ("taxes", []),
    ]:
        values = deepcopy(base)
        values[field] = value
        assert reconcile(values)[0] == "unsupported"
    values = deepcopy(base)
    values["taxes"] *= 2
    assert reconcile(values)[0] == "unsupported"
    values = deepcopy(base)
    extra = deepcopy(values["lines"][0])
    extra["rate"] = "7"
    values["lines"].append(extra)
    assert reconcile(values)[0] == "unsupported"
    values = deepcopy(base)
    values["lines"][0]["net"] = "1.00"
    state, result = reconcile(values)
    assert state == "rejected"
    assert not result["checks"][0]["matches"]


def test_exempt_and_reverse_charge_reconciliation():
    for category in ["E", "AE"]:
        values = parsed()["parsed"]
        for row in values["lines"] + values["taxes"]:
            row["category"], row["rate"] = category, "0"
        for tax in values["taxes"]:
            tax["tax"] = "0.00"
        values["amounts"]["tax"] = "0.00"
        values["amounts"]["gross"] = values["amounts"]["due"] = values["amounts"]["net"]
        assert reconcile(values)[0] == "accepted"
        values["lines"][0]["rate"] = "7"
        assert reconcile(values)[0] == "unsupported"


def test_entry_points_deduplicate_and_retry_preserves_evidence(inbox, receiver, client):
    source = FIXTURES / "ubl.xml"
    doc, _ = ingest_document(inbox.pk, source.read_bytes(), user=receiver)
    first = doc.latest_attempt
    assert first.parsing_state == first.reconciliation_state == "accepted"
    output = io.StringIO()
    call_command(
        "receive_document",
        user=receiver.username,
        inbox=inbox.pk,
        file=source,
        stdout=output,
    )
    summary = json.loads(output.getvalue())
    assert summary["receipt"] == doc.pk and not summary["created"]
    assert summary["findings"] == first.findings
    client.force_login(receiver)
    response = client.post(
        reverse("admin:xrechnung_upload"),
        {
            "inbox": inbox.pk,
            "document": SimpleUploadedFile("invoice.xml", source.read_bytes()),
        },
    )
    assert response.status_code == 302
    assert ReceivedDocument.objects.count() == ValidationAttempt.objects.count() == 1
    review = client.get(response.url)
    assert review.status_code == 200 and b"amounts.due" in review.content
    original = client.get(reverse("admin:xrechnung_original", args=[doc.pk]))
    assert b"".join(original.streaming_content) == source.read_bytes()
    assert original["X-Content-Type-Options"] == "nosniff"
    assert (
        client.get(reverse("admin:xrechnung_retry", args=[doc.pk])).status_code == 405
    )
    response = client.post(reverse("admin:xrechnung_retry", args=[doc.pk]))
    assert response.status_code == 302 and doc.attempts.count() == 2
    first.refresh_from_db()
    assert first.parsed == doc.latest_attempt.parsed
    with pytest.raises(ValidationError):
        first.parsed = {}
        first.save()
    output = io.StringIO()
    call_command(
        "receive_document", user=receiver.username, retry=doc.pk, stdout=output
    )
    assert json.loads(output.getvalue())["attempt"] == doc.latest_attempt.pk
    assert doc.attempts.count() == 3


def test_admin_csrf_scope_readonly_and_downloads(
    inbox, receiver, django_user_model, client
):
    doc, _ = ingest_document(inbox.pk, b"<other/>", user=receiver)
    attempt = ValidationAttempt.objects.create(
        document=doc,
        processing_state="completed",
        validation_state="rejected",
        report=ContentFile(b"<report/>", name="r.xml"),
        extracted_xml=ContentFile(b"<xml/>", name="e.xml"),
        parsed={"number": "<script>alert(1)</script>"},
    )
    client.force_login(receiver)
    assert (
        b"&lt;script&gt;"
        in client.get(reverse("admin:xrechnung_receipt", args=[doc.pk])).content
    )
    for kind, expected in [("report", b"<report/>"), ("extracted_xml", b"<xml/>")]:
        response = client.get(
            reverse("admin:xrechnung_evidence", args=[attempt.pk, kind])
        )
        assert b"".join(response.streaming_content) == expected
    assert (
        client.get(
            reverse("admin:xrechnung_evidence", args=[attempt.pk, "other"])
        ).status_code
        == 404
    )
    secure = Client(enforce_csrf_checks=True)
    secure.force_login(receiver)
    assert secure.post(reverse("admin:xrechnung_upload"), {}).status_code == 403
    assert (
        secure.post(reverse("admin:xrechnung_retry", args=[doc.pk])).status_code == 403
    )
    for model, pk in [
        ("receiveddocument", doc.pk),
        ("validationattempt", attempt.pk),
        ("inbox", inbox.pk),
    ]:
        assert (
            client.post(
                reverse(f"admin:django_xrechnung_{model}_change", args=[pk]), {}
            ).status_code
            == 403
        )
        assert (
            client.post(
                reverse(f"admin:django_xrechnung_{model}_delete", args=[pk]), {}
            ).status_code
            == 403
        )
        assert (
            client.get(
                reverse(f"admin:django_xrechnung_{model}_changelist")
            ).status_code
            == 200
        )
    other = django_user_model.objects.create_user(username="other", is_staff=True)
    other.user_permissions.set(receiver.user_permissions.all())
    client.force_login(other)
    scoped = [
        ("xrechnung_receipt", [doc.pk]),
        ("xrechnung_original", [doc.pk]),
        ("xrechnung_evidence", [attempt.pk, "report"]),
    ]
    for name, args in scoped:
        assert client.get(reverse("admin:" + name, args=args)).status_code == 404
    assert (
        client.post(reverse("admin:xrechnung_retry", args=[doc.pk])).status_code == 404
    )
    response = client.post(
        reverse("admin:xrechnung_upload"),
        {"inbox": inbox.pk, "document": SimpleUploadedFile("a.xml", b"<other/>")},
    )
    assert response.status_code == 200 and b"Select a valid choice" in response.content
    # ...until someone grants the cross-owner permission on purpose, which is the
    # supported alternative to making a shared-mailbox worker a superuser.
    other.user_permissions.add(
        Permission.objects.get(codename="manage_all_inboxes")
    )
    client.force_login(django_user_model.objects.get(pk=other.pk))
    for name, args in scoped:
        assert client.get(reverse("admin:" + name, args=args)).status_code == 200

    other.user_permissions.clear()
    assert client.get(reverse("admin:xrechnung_upload")).status_code == 403


@pytest.mark.parametrize(
    "options",
    [
        {"user": "missing", "file": FIXTURES / "ubl.xml", "inbox": 1},
        {"file": FIXTURES / "ubl.xml"},
        {"file": FIXTURES / "missing.xml", "inbox": 1},
        {"retry": 1, "inbox": 1},
        {"retry": 999},
    ],
)
def test_command_errors(receiver, options):
    with pytest.raises(CommandError):
        call_command("receive_document", **{"user": receiver.username, **options})


def test_admin_upload_validation_and_empty_evidence(inbox, receiver, client, settings):
    client.force_login(receiver)
    url = reverse("admin:xrechnung_upload")
    assert client.get(url).status_code == 200
    settings.DJANGO_XRECHNUNG = {"INBOUND_LIMITS": {"input_bytes": 1}}
    response = client.post(
        url, {"inbox": inbox.pk, "document": SimpleUploadedFile("a.xml", b"<other/>")}
    )
    assert response.status_code == 200 and b"admission byte limit" in response.content
    assert not ReceivedDocument.objects.exists()
    settings.DJANGO_XRECHNUNG = {}
    doc, _ = ingest_document(inbox.pk, b"<other/>", user=receiver)
    assert (
        client.get(
            reverse("admin:xrechnung_evidence", args=[doc.latest_attempt.pk, "report"])
        ).status_code
        == 404
    )


def test_admin_upload_commits_with_atomic_requests(inbox, receiver, client, settings):
    from django.db import connection

    original = connection.settings_dict.get("ATOMIC_REQUESTS", False)
    connection.settings_dict["ATOMIC_REQUESTS"] = True
    try:
        client.force_login(receiver)
        response = client.post(
            reverse("admin:xrechnung_upload"),
            {"inbox": inbox.pk, "document": SimpleUploadedFile("a.xml", b"<other/>")},
        )
        assert response.status_code == 302
        doc = ReceivedDocument.objects.get()
        assert (
            client.post(reverse("admin:xrechnung_retry", args=[doc.pk])).status_code
            == 302
        )
        assert doc.attempts.count() == 2
    finally:
        connection.settings_dict["ATOMIC_REQUESTS"] = original


def test_cii_parser_unavailable_does_not_prevent_inspection(tmp_path, monkeypatch):
    import sys

    from django_xrechnung.inbound import DEFAULT_LIMITS
    from django_xrechnung.inbound_worker import inspect_xml

    source = tmp_path / "source.xml"
    source.write_bytes((FIXTURES / "en16931.xml").read_bytes())
    monkeypatch.setitem(sys.modules, "drafthorse.models.document", None)
    result = inspect_xml(source, DEFAULT_LIMITS, snapshot_path=tmp_path / "parsed.json")
    assert result["syntax"] == "cii"
    snapshot = json.loads((tmp_path / "parsed.json").read_text())
    assert snapshot["parsing_state"] == "unavailable"
    assert snapshot["reconciliation_state"] == "not_run"


def test_cii_parser_failure_does_not_prevent_validation_inspection(
    tmp_path, monkeypatch
):
    from drafthorse.models.document import Document

    from django_xrechnung.inbound import DEFAULT_LIMITS
    from django_xrechnung.inbound_worker import inspect_xml

    def fail(*args, **kwargs):
        raise ValueError("Unsupported CII data")

    monkeypatch.setattr(Document, "parse", fail)
    source = tmp_path / "source.xml"
    source.write_bytes((FIXTURES / "en16931.xml").read_bytes())
    assert (
        inspect_xml(source, DEFAULT_LIMITS, snapshot_path=tmp_path / "parsed.json")[
            "syntax"
        ]
        == "cii"
    )
    assert (
        json.loads((tmp_path / "parsed.json").read_text())["parsing_state"]
        == "rejected"
    )


@pytest.mark.parametrize("document_type", ["380", "381", "384"])
def test_outbound_subset_roundtrips_with_mixed_vat_and_references(
    mixed_invoice, invoice_factory, document_type
):
    from decimal import Decimal

    from django_xrechnung.models import XRechnungLineItem
    from django_xrechnung.services import calculate_totals
    from django_xrechnung.ubl import render_ubl

    invoice = mixed_invoice
    for position, category in [(4, "E"), (5, "AE")]:
        XRechnungLineItem.objects.create(
            invoice=invoice,
            position=position,
            description=category,
            quantity=Decimal("2.001"),
            unit_price=Decimal("10.005"),
            tax_category=category,
            tax_rate=0,
        )
    invoice.tax_exemption_reason = "Example exemption & reason"
    invoice.invoice_type = document_type
    invoice.adjustment_reason = "Example correction"
    invoice.preceding_invoice = invoice_factory()
    lines = list(invoice.line_items.all())
    xml = render_ubl(invoice, lines, calculate_totals(lines))
    result = parse_values(
        etree.fromstring(xml),
        "ubl_credit_note" if document_type == "381" else "ubl_invoice",
    )
    assert result["reconciliation_state"] == "accepted"
    snapshot = result["parsed"]
    assert snapshot["amounts"]["due"] == "180.55"
    assert snapshot["preceding_number"] == invoice.preceding_invoice.invoice_number
    assert snapshot["note"] == invoice.adjustment_reason
    assert snapshot["supplier"]["contact_email"] == invoice.supplier_contact_email
    assert snapshot["payment"]["account"] == invoice.payment_account
    assert (
        snapshot["payment"]["due_date"] == str(invoice.due_date)
        if document_type == "381"
        else snapshot["due_date"] == str(invoice.due_date)
    )
    assert (
        next(t for t in snapshot["taxes"] if t["category"] == "E")["exemption_reason"]
        == invoice.tax_exemption_reason
    )


@pytest.mark.parametrize("name", ["ubl.xml", "en16931.xml", "ubl-credit.xml"])
def test_invoice_view_lays_out_the_asserted_values(inbox, receiver, client, name):
    doc, _ = ingest_document(inbox.pk, (FIXTURES / name).read_bytes(), user=receiver)
    values = doc.latest_attempt.parsed
    client.force_login(receiver)
    response = client.get(reverse("admin:xrechnung_invoice", args=[doc.pk]))
    assert response.status_code == 200
    page = response.content.decode()
    for value in [
        values["number"],
        values["supplier"]["name"],
        values["buyer"]["name"],
        values["lines"][0]["net"],
        values["amounts"]["due"] + " " + values["currency"],
    ]:
        assert value in page or value.replace("&", "&amp;") in page
    # CII dates are YYYYMMDD; neither syntax leaks its lexical form into the page.
    assert response.context["invoice"]["issue_date"].year > 2000
    assert reverse("admin:xrechnung_invoice", args=[doc.pk]) in client.get(
        reverse("admin:xrechnung_receipt", args=[doc.pk])
    ).content.decode()


def test_invoice_view_attempt_choice_scope_and_escaping(
    inbox, receiver, django_user_model, client
):
    doc, _ = ingest_document(inbox.pk, (FIXTURES / "ubl.xml").read_bytes(), user=receiver)
    read = doc.latest_attempt
    failed = ValidationAttempt.objects.create(
        document=doc, processing_state="failed", validation_state="unavailable"
    )
    hostile = ValidationAttempt.objects.create(
        document=doc,
        processing_state="completed",
        validation_state="rejected",
        reconciliation_state="rejected",
        parsed={"number": "<script>alert(1)</script>", "type": "999", "lines": "x"},
    )
    client.force_login(receiver)
    url = reverse("admin:xrechnung_invoice", args=[doc.pk])
    # The newest attempt that read anything wins over a later one that read nothing.
    assert client.get(url).context["attempt"] == hostile
    page = client.get(url).content.decode()
    assert "&lt;script&gt;" in page and "<script>alert" not in page
    assert "do not add up" in page and "Document type code" in page
    assert client.get(url, {"attempt": read.pk}).context["attempt"] == read
    empty = client.get(url, {"attempt": failed.pk})
    assert empty.status_code == 200 and b"No invoice values" in empty.content
    assert client.get(url, {"attempt": "x"}).status_code == 404
    assert client.get(url, {"attempt": 10**9}).status_code == 404

    other_doc, _ = ingest_document(inbox.pk, b"<other/>", user=receiver)
    assert client.get(url, {"attempt": other_doc.latest_attempt.pk}).status_code == 404
    other = django_user_model.objects.create_user(username="other", is_staff=True)
    other.user_permissions.set(receiver.user_permissions.all())
    client.force_login(other)
    assert client.get(url).status_code == 404
