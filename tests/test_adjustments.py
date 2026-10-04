from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from lxml import etree
from pypdf import PdfReader

from django_xrechnung.models import XRechnungInvoice
from django_xrechnung.services import (
    create_adjustment,
    finalize_invoice,
    validate_invoice,
)
from django_xrechnung.ubl import NS
from tests.validation_helpers import accepted_validation

pytestmark = pytest.mark.django_db


def adjustment(source, invoice_type="381", **overrides):
    return create_adjustment(
        source,
        **{
            "invoice_number": "ADJUST-001",
            "invoice_date": date(2026, 9, 10),
            "invoice_type": invoice_type,
            "adjustment_reason": "Correction & review <details>",
            **overrides,
        },
    )


@pytest.fixture
def issued(mixed_invoice, monkeypatch):
    # Fast workflow tests; real KoSIT coverage below does not use these substitutes.
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *args: b"pdf")
    return finalize_invoice(mixed_invoice)


@pytest.mark.parametrize("kind", ["381", "384"])
def test_copy_is_independent_and_preserves_original(issued, kind, settings):
    original_xml, original_pdf = issued.xml_content, bytes(issued.pdf_content)
    settings.DJANGO_XRECHNUNG["SELLER_DEFAULTS"] = {"supplier_name": "Changed defaults"}
    draft = adjustment(issued, kind)
    assert draft.status == "draft"
    assert draft.preceding_invoice == issued
    assert draft.owner == issued.owner
    assert draft.supplier_name == issued.supplier_name
    assert draft.total_amount == Decimal("140.51")
    assert not draft.xml_content and not draft.pdf_content
    assert draft.due_date is None
    if kind == "381":
        assert (
            draft.payment_account
            == draft.payment_account_name
            == draft.payment_terms
            == ""
        )
        with pytest.raises(ValidationError, match="payment_account"):
            finalize_invoice(draft)
    line = draft.line_items.get(position=1)
    line.quantity = Decimal("1")
    line.save()
    draft.payment_account = "DE02120300000000202051"
    draft.payment_account_name = "Refund recipient"
    draft.due_date = date(2026, 10, 10)
    draft.save()
    finished = finalize_invoice(draft)
    assert finished.total_amount == Decimal("81.01")
    assert finalize_invoice(finished).xml_content == finished.xml_content
    with pytest.raises(ValidationError, match="cannot be edited"):
        finished.save()
    with pytest.raises(ValidationError, match="cannot be deleted"):
        finished.delete()
    with pytest.raises(ValidationError, match="cannot be edited"):
        line.save()
    issued.refresh_from_db()
    assert issued.total_amount == Decimal("140.51")
    assert (
        issued.xml_content == original_xml and bytes(issued.pdf_content) == original_pdf
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"invoice_type": "380"},
        {"adjustment_reason": " "},
        {"invoice_date": date(2026, 9, 8)},
        {"invoice_number": "INV-0001"},
    ],
)
def test_invalid_adjustment_does_not_leave_partial_copy(issued, overrides):
    count = XRechnungInvoice.objects.count()
    with pytest.raises(ValidationError):
        adjustment(issued, **overrides)
    assert XRechnungInvoice.objects.count() == count


def test_draft_source_rejected(invoice):
    with pytest.raises(ValidationError, match="Only finalized"):
        adjustment(invoice)


def test_references_validated_even_without_copy_helper(issued, invoice_factory):
    draft = invoice_factory(invoice_type="381", adjustment_reason="Refund")
    with pytest.raises(ValidationError, match="Select the finalized"):
        validate_invoice(draft, list(draft.line_items.all()))
    draft.preceding_invoice = draft
    with pytest.raises(ValidationError, match="Reference a finalized"):
        draft.full_clean()
    draft.preceding_invoice = issued
    draft.invoice_type = "380"
    with pytest.raises(ValidationError, match="Use a credit note"):
        draft.full_clean()


def test_credit_cannot_be_source_but_corrected_invoice_can(issued):
    correction = adjustment(issued, "384")
    correction.due_date = date(2026, 10, 10)
    correction.save()
    correction = finalize_invoice(correction)
    credit = adjustment(correction, invoice_number="CREDIT-002")
    credit.payment_account = "DE02120300000000202051"
    credit.due_date = date(2026, 10, 10)
    credit.save()
    credit = finalize_invoice(credit)
    with pytest.raises(ValidationError, match="Only finalized"):
        adjustment(credit, invoice_number="INVALID")


def test_admin_copy_flow_and_reference_visibility(
    client, accountant, issued, invoice_factory
):
    client.force_login(accountant)
    url = reverse("admin:django_xrechnung_xrechnunginvoice_adjust", args=[issued.pk])
    count = XRechnungInvoice.objects.count()
    assert client.get(url).status_code == 200
    assert XRechnungInvoice.objects.count() == count  # GET is read-only
    data = {
        "invoice_number": "ADMIN-CREDIT",
        "invoice_date": "2026-09-10",
        "invoice_type": "381",
        "adjustment_reason": "Return",
    }
    response = client.post(url, data)
    assert response.status_code == 302
    draft = XRechnungInvoice.objects.get(invoice_number="ADMIN-CREDIT")
    assert draft.preceding_invoice == issued and draft.owner == accountant
    assert client.get(response.url).status_code == 200
    duplicate = client.post(url, data)
    assert duplicate.status_code == 200
    assert "already exists" in duplicate.content.decode()
    hidden = finalize_invoice(invoice_factory())
    hidden_url = reverse(
        "admin:django_xrechnung_xrechnunginvoice_adjust", args=[hidden.pk]
    )
    assert client.get(hidden_url).status_code == 404
    assert client.post(hidden_url, data).status_code == 404
    # Corrections come only from the adjust action: the ordinary add form offers
    # neither a document type nor an invoice to adjust.
    response = client.get(reverse("admin:django_xrechnung_xrechnunginvoice_add"))
    form = response.context["adminform"].form
    assert "preceding_invoice" not in form.fields and "invoice_type" not in form.fields
    # On the correction draft, what it adjusts is shown but fixed.
    change = client.get(reverse("admin:django_xrechnung_xrechnunginvoice_change", args=[draft.pk]))
    form = change.context["adminform"].form
    assert "preceding_invoice" not in form.fields and "adjustment_reason" in form.fields
    assert issued.invoice_number in change.content.decode()
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(accountant)
    assert csrf_client.post(url, data).status_code == 403
    # Lines are part of the invoice: line-item permissions play no part, the
    # invoice's own change permission does.
    accountant.user_permissions.remove(
        *Permission.objects.filter(
            codename__in=["add_xrechnunglineitem", "change_xrechnunglineitem"]
        )
    )
    assert client.get(url).status_code == 200
    accountant.user_permissions.remove(
        Permission.objects.get(codename="change_xrechnunginvoice")
    )
    assert client.post(url, data).status_code == 403


def test_reference_and_type_visible_in_json_and_html(client, accountant, issued):
    draft = adjustment(issued)
    client.force_login(accountant)
    data = client.get(
        reverse("django_xrechnung:api_invoice_detail", args=[draft.pk])
    ).json()
    assert data["invoice_type"] == "381"
    assert data["preceding_invoice"]["invoice_number"] == issued.invoice_number
    assert data["adjustment_reason"] == draft.adjustment_reason
    response = client.get(reverse("django_xrechnung:invoice_detail", args=[draft.pk]))
    assert "Credit note" in response.content.decode()
    assert "Correction &amp; review &lt;details&gt;" in response.content.decode()


@pytest.mark.kosit
@pytest.mark.parametrize("kind", ["381", "384"])
def test_official_adjustment_xml_pdf_and_reference(mixed_invoice, kind):
    source = finalize_invoice(mixed_invoice)
    draft = adjustment(source, kind)
    draft.payment_account = "DE02120300000000202051"
    draft.payment_account_name = "Beispielverwaltung"
    draft.due_date = date(2026, 10, 10)
    draft.save()
    finished = finalize_invoice(draft)
    namespaces = {key: value for key, value in NS.items() if key}
    root = etree.fromstring(finished.xml_content.encode())
    credit = kind == "381"
    document = "CreditNote" if credit else "Invoice"
    assert (
        root.tag
        == f"{{urn:oasis:names:specification:ubl:schema:xsd:{document}-2}}{document}"
    )
    assert (
        root.find(
            "cbc:CreditNoteTypeCode" if credit else "cbc:InvoiceTypeCode", namespaces
        ).text
        == kind
    )
    assert (
        root.find(
            "cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID", namespaces
        ).text
        == source.invoice_number
    )
    assert (
        root.find(
            "cac:BillingReference/cac:InvoiceDocumentReference/cbc:IssueDate",
            namespaces,
        ).text
        == "2026-09-09"
    )
    assert root.find("cbc:Note", namespaces).text == draft.adjustment_reason
    assert (
        root.find("cac:LegalMonetaryTotal/cbc:PayableAmount", namespaces).text
        == "140.51"
    )
    line_name = "cac:CreditNoteLine" if credit else "cac:InvoiceLine"
    quantity_name = "cbc:CreditedQuantity" if credit else "cbc:InvoicedQuantity"
    assert len(root.findall(line_name, namespaces)) == 3
    assert root.find(f"{line_name}/{quantity_name}", namespaces).text == "2.000"
    due_path = "cac:PaymentMeans/cbc:PaymentDueDate" if credit else "cbc:DueDate"
    assert root.find(due_path, namespaces).text == "2026-10-10"
    pdf = PdfReader(BytesIO(bytes(finished.pdf_content)))
    text = " ".join(" ".join(page.extract_text() for page in pdf.pages).split())
    for expected in [
        finished.document_title,
        source.invoice_number,
        "09.09.2026",
        "Correction & review <details>",
        "140.51 EUR",
        "7.00%",
        "19.00%",
    ]:
        assert expected in text
    if credit:
        assert "Gutschriftbetrag" in text and "Erstattung" in text
    assert finished.validation_report and finished.validator_version


def test_unsaved_source_rejected():
    with pytest.raises(ValidationError, match="Only finalized"):
        adjustment(XRechnungInvoice())


def test_failed_line_copy_rolls_back_whole_draft(issued, monkeypatch):
    from django_xrechnung.models import XRechnungLineItem

    count = XRechnungInvoice.objects.count()
    original_save = XRechnungLineItem.save

    def fail_second_line(self, *args, **kwargs):
        if self.position == 2:
            raise ValidationError("Copy failure")
        return original_save(self, *args, **kwargs)

    monkeypatch.setattr(XRechnungLineItem, "save", fail_second_line)
    with pytest.raises(ValidationError, match="Copy failure"):
        adjustment(issued)
    assert XRechnungInvoice.objects.count() == count
    assert issued.line_items.count() == 3
