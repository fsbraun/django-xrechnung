"""Every failure exit in validation, finalization, and access control.

The branch-coverage gate exists to keep these paths exercised: a failure exit
that no test reaches can stop failing without anyone noticing, and each one here
is what prevents an unvalidated or unauthorized document from being stored.
"""

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from django_xrechnung.kosit import JAR_NAME
from django_xrechnung.models import (
    XRechnungInvoice,
    XRechnungLineItem,
    recalculate_invoice,
)
from django_xrechnung.rules import line_amount, validate_invoice
from django_xrechnung.services import finalize_invoice
from django_xrechnung.validation import (
    VALIDATOR_LABEL,
    ValidatorUnavailable,
    validator_home,
)
from tests.validation_helpers import accepted_validation

# --- Validator installation integrity -------------------------------------


def _installation(tmp_path, *, version=VALIDATOR_LABEL, files=None, contents=b"jar"):
    """Build a fake validator installation with a manifest of SHA-256 digests."""
    import hashlib

    home = tmp_path / "kosit"
    home.mkdir()
    (home / JAR_NAME).write_bytes(contents)
    (home / "scenarios.xml").write_bytes(b"<scenarios/>")
    if files is None:
        files = {
            name: hashlib.sha256((home / name).read_bytes()).hexdigest()
            for name in (JAR_NAME, "scenarios.xml")
        }
    (home / "manifest.json").write_text(
        json.dumps({"version": version, "files": files}), encoding="utf-8"
    )
    return home


def test_absent_manifest_fails_closed(settings, tmp_path):
    home = tmp_path / "empty"
    home.mkdir()
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(home)}
    with pytest.raises(ValidatorUnavailable):
        validator_home()


def test_wrong_validator_version_fails_closed(settings, tmp_path):
    home = _installation(tmp_path, version="KoSIT 0.0.0; XRechnung 0.0")
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(home)}
    with pytest.raises(ValidatorUnavailable):
        validator_home()


def test_incomplete_installation_fails_closed(settings, tmp_path):
    # The manifest omits scenarios.xml, so the installation is not the pinned one.
    home = _installation(tmp_path, files={JAR_NAME: "0" * 64})
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(home)}
    with pytest.raises(ValidatorUnavailable):
        validator_home()


def test_modified_validator_fails_closed(settings, tmp_path):
    home = _installation(tmp_path)
    # Replace the jar after the manifest recorded its digest.
    (home / JAR_NAME).write_bytes(b"tampered")
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(home)}
    with pytest.raises(ValidatorUnavailable):
        validator_home()


def test_manifest_file_outside_installation_fails_closed(settings, tmp_path):
    outside = tmp_path / "outside.jar"
    outside.write_bytes(b"jar")
    home = _installation(tmp_path, files={"../outside.jar": "0" * 64})
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(home)}
    with pytest.raises(ValidatorUnavailable):
        validator_home()


def test_malformed_manifest_fails_closed(settings, tmp_path):
    home = tmp_path / "kosit"
    home.mkdir()
    (home / "manifest.json").write_text("{not json", encoding="utf-8")
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": str(home)}
    with pytest.raises(ValidatorUnavailable):
        validator_home()


# --- Finalization failure exits -------------------------------------------


@pytest.mark.django_db
def test_non_finite_amounts_are_rejected(invoice):
    line = invoice.line_items.first()
    line.quantity = Decimal("NaN")
    with pytest.raises(ValidationError):
        line_amount(line)


@pytest.mark.django_db
def test_finalized_invoice_cannot_be_recalculated(invoice, monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    finalize_invoice(invoice)
    invoice.refresh_from_db()
    with pytest.raises(ValidationError, match="cannot be recalculated"):
        recalculate_invoice(invoice, using=invoice._state.db)


@pytest.mark.django_db
def test_due_date_before_invoice_date_is_rejected(invoice):
    invoice.due_date = invoice.invoice_date - timedelta(days=1)
    with pytest.raises(ValidationError) as caught:
        validate_invoice(invoice, list(invoice.line_items.all()))
    assert "due_date" in caught.value.message_dict


@pytest.mark.django_db
def test_blank_line_description_is_rejected(invoice):
    lines = list(invoice.line_items.all())
    lines[0].description = "   "
    with pytest.raises(ValidationError) as caught:
        validate_invoice(invoice, lines)
    assert any("description" in key for key in caught.value.message_dict)


@pytest.mark.django_db
def test_inconsistent_stored_line_total_is_rejected(invoice):
    lines = list(invoice.line_items.all())
    lines[0].line_total = Decimal("1.00")
    with pytest.raises(ValidationError) as caught:
        validate_invoice(invoice, lines)
    assert any("total" in key for key in caught.value.message_dict)


@pytest.mark.django_db
def test_bulk_updates_cannot_bypass_invoice_safeguards(invoice):
    """The queryset guard is itself a failure exit worth holding in place."""
    line = invoice.line_items.first()
    with pytest.raises(ValidationError, match="bulk updates bypass"):
        XRechnungLineItem.objects.filter(pk=line.pk).update(description="x")


@pytest.mark.django_db
def test_pdf_failure_rolls_back_finalization(invoice, monkeypatch):
    """A PDF failure must leave the invoice a draft with no stored artifacts."""
    from django_xrechnung.pdf import PDFUnavailable

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )

    def unavailable(*args, **kwargs):
        raise PDFUnavailable("no rendering backend")

    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", unavailable)
    with pytest.raises(PDFUnavailable):
        finalize_invoice(invoice)

    stored = XRechnungInvoice.objects.get(pk=invoice.pk)
    assert stored.status == XRechnungInvoice.Status.DRAFT
    assert stored.xml_content == ""
    assert bytes(stored.pdf_content) == b""
    assert stored.validation_report == ""
    assert stored.finalized_at is None


@pytest.mark.django_db
def test_pdf_template_refuses_external_resources():
    """The PDF url_fetcher must refuse network and file access outright."""
    from django_xrechnung.pdf import _no_external_resources

    with pytest.raises(ValueError, match="External resources are disabled"):
        _no_external_resources("https://example.org/logo.png")


# --- Access control failure exits -----------------------------------------


@pytest.mark.django_db
def test_list_filters_reject_malformed_dates(client, accountant, invoice):
    client.force_login(accountant)
    response = client.get(
        reverse("django_xrechnung:invoice_list"), {"start_date": "not-a-date"}
    )
    assert response.status_code == 200
    assert list(response.context["invoices"]) == []


@pytest.mark.django_db
def test_list_filters_by_supplier_and_date_range(client, accountant, invoice):
    client.force_login(accountant)
    url = reverse("django_xrechnung:invoice_list")
    hit = client.get(url, {"supplier": "Müller"})
    assert list(hit.context["invoices"]) == [invoice]

    miss = client.get(url, {"supplier": "Nonexistent GmbH"})
    assert list(miss.context["invoices"]) == []

    ranged = client.get(
        url,
        {
            "start_date": invoice.invoice_date.isoformat(),
            "end_date": (invoice.invoice_date + timedelta(days=1)).isoformat(),
        },
    )
    assert list(ranged.context["invoices"]) == [invoice]

    outside = client.get(
        url, {"start_date": (invoice.invoice_date + timedelta(days=2)).isoformat()}
    )
    assert list(outside.context["invoices"]) == []


@pytest.mark.django_db
def test_json_api_supplier_filter_respects_ownership(
    client, accountant, invoice, invoice_factory, django_user_model
):
    other = django_user_model.objects.create_user(username="other", password="pw")
    invoice_factory(owner=other, invoice_number="OTHER-0001")

    client.force_login(accountant)
    response = client.get(reverse("django_xrechnung:api_invoice_list"), {"supplier": "Müller"})
    assert response.status_code == 200
    numbers = [row["invoice_number"] for row in response.json()["invoices"]]
    assert numbers == [invoice.invoice_number]
    assert "OTHER-0001" not in numbers


@pytest.mark.django_db
def test_finalize_rejects_invoice_owned_by_another_user(
    client, accountant, invoice_factory, django_user_model
):
    other = django_user_model.objects.create_user(
        username="stranger", password="pw", is_staff=True
    )
    foreign = invoice_factory(owner=other, invoice_number="FOREIGN-0001")
    client.force_login(accountant)
    response = client.post(reverse("django_xrechnung:invoice_finalize", args=[foreign.pk]))
    assert response.status_code == 404
    foreign.refresh_from_db()
    assert foreign.status == XRechnungInvoice.Status.DRAFT
    assert foreign.xml_content == ""
