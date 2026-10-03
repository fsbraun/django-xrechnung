"""Operations on invoices, each one complete and in its own transaction.

The calculations and checks these build on live in ``django_xrechnung.rules``.
They are imported here as well, so ``services.calculate_totals`` and
``services.validate_invoice`` keep working where existing code uses them.
"""

import copy
import hashlib
from importlib.metadata import version

from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .models import recalculate_invoice, recalculate_line  # noqa: F401  (re-exported)
from .rules import (  # noqa: F401  (re-exported: public before the split)
    CENT,
    MAX_AMOUNT,
    Totals,
    apply_totals,
    calculate_totals,
    german_iban,
    line_adjustments,
    line_amount,
    money,
    validate_invoice,
)


def create_invoice(**values):
    """Create a draft from seller defaults, with explicit values taking precedence.

    Defaults are copied once; later configuration changes never alter the invoice.
    Like direct model creation, this is a trusted Python API, without authorization.
    """
    from .defaults import get_seller_defaults
    from .models import XRechnungInvoice

    return XRechnungInvoice.objects.create(**(get_seller_defaults() | values))


def create_adjustment(
    source, *, invoice_number, invoice_date, invoice_type, adjustment_reason
):
    """Copy a persisted finalized invoice into a new credit/correction draft.

    Trusted Python API: callers enforce access and creation permissions. Amounts
    remain positive. Credit drafts require explicit refund payment instructions.
    """
    from .models import (
        XRechnungCashDiscount,
        XRechnungInvoice,
        XRechnungLineAllowanceCharge,
        XRechnungLineItem,
    )

    using = source._state.db or router.db_for_write(XRechnungInvoice, instance=source)
    with transaction.atomic(using=using):
        source = XRechnungInvoice.objects.using(using).filter(pk=source.pk).first()
        if (
            source is None
            or source.status != "finalized"
            or source.invoice_type not in {"380", "384"}
        ):
            raise ValidationError(
                _("Only finalized invoices can be credited or corrected.")
            )
        if invoice_type not in {"381", "384"}:
            raise ValidationError(
                _("Choose credit note (381) or corrected invoice (384).")
            )
        # Copy only editable business fields; never artifacts or calculated totals.
        values = {
            field.attname: getattr(source, field.attname)
            for field in source._meta.concrete_fields
            if field.editable and not field.primary_key
        }
        values.update(
            invoice_number=invoice_number,
            invoice_date=invoice_date,
            invoice_type=invoice_type,
            preceding_invoice_id=source.pk,
            adjustment_reason=adjustment_reason,
            due_date=None,
        )
        if invoice_type == "381":
            values.update(payment_account="", payment_account_name="", payment_terms="")
        draft = XRechnungInvoice(**values)
        draft._state.db = using
        draft.full_clean()
        draft.save(using=using)
        for line in (
            source.line_items.using(using)
            .prefetch_related("allowance_charges")
            .order_by("position")
        ):
            values = {
                field.attname: getattr(line, field.attname)
                for field in line._meta.concrete_fields
                if field.editable and not field.primary_key and field.name != "invoice"
            }
            copy_of_line = XRechnungLineItem.objects.using(using).create(
                invoice=draft, **values
            )
            # An adjustment restates the original, so its discounts come along.
            for row in line.allowance_charges.all():
                XRechnungLineAllowanceCharge.objects.using(using).create(
                    line=copy_of_line,
                    **{
                        field.attname: getattr(row, field.attname)
                        for field in row._meta.concrete_fields
                        if field.editable
                        and not field.primary_key
                        and field.name != "line"
                    },
                )
        # A correction restates the terms too; a credit note offers no discount.
        if invoice_type == "384":
            for row in source.cash_discounts.using(using).all():
                XRechnungCashDiscount.objects.using(using).create(
                    invoice=draft,
                    days=row.days,
                    percentage=row.percentage,
                    base_amount=row.base_amount,
                )
        draft.refresh_from_db()
        return draft


def finalize_invoice(invoice):
    """Validate and store XML/PDF atomically. Repeated calls return the same artifacts.

    Permissions belong to the caller (admin/view); trusted Python integrations can
    call this service directly. No remote service receives invoice data.
    """
    from .artifacts import store_artifacts
    from .cii import PROFILES, render_cii, require_cii
    from .config import config
    from .hooks import (
        invoice_finalized,
        invoice_finalizing,
        send_after_commit,
        send_blocking,
    )
    from .hybrid import checker, validate_hybrid
    from .models import XRechnungInvoice
    from .numbering import assign_number
    from .pdf import render_pdf
    from .snapshot import freeze_invoice
    from .ubl import render_ubl
    from .validation import VALIDATOR_LABEL, require_accepted, validate_generated

    if not isinstance(invoice, XRechnungInvoice):
        raise ValidationError(_("Only outbound invoice drafts can be finalized."))

    using = invoice._state.db or router.db_for_write(XRechnungInvoice, instance=invoice)
    with transaction.atomic(using=using):
        current = (
            XRechnungInvoice.objects.using(using).select_for_update().get(pk=invoice.pk)
        )
        if current.status == XRechnungInvoice.Status.FINALIZED:
            return current
        lines = list(
            current.line_items.using(using)
            .prefetch_related("allowance_charges")
            .order_by("position")
        )
        totals = validate_invoice(current, lines)
        # The host's chance to refuse, before a number is spent or anything is
        # rendered. A receiver that raises aborts the whole transaction, and may
        # instead set invoice_number to impose its own numbering.
        send_blocking(
            invoice_finalizing,
            XRechnungInvoice,
            invoice=current,
            lines=lines,
            totals=totals,
        )
        # The number goes into the XML and the PDF, so it has to exist before
        # anything is rendered. Allocating here holds the counter lock for the
        # rest of the transaction, which is what makes the sequence gap-free:
        # a failure below rolls the number back with everything else.
        assign_number(current, using)
        settings = copy.deepcopy(config.snapshot())
        if current.xml_syntax == "cii":
            require_cii()
        # Verify the checker before rendering anything, then reuse that one result.
        jar = checker(settings) if current.pdf_mode == "facturx" else None
        snapshot = freeze_invoice(current, lines, totals)
        xml = (
            render_cii(snapshot)
            if current.xml_syntax == "cii"
            else render_ubl(snapshot)
        )
        # Our own bytes: validated directly, without the untrusted-input pipeline.
        validation = validate_generated(
            xml,
            syntax=current.xml_syntax,
            profile=PROFILES[current.xml_profile],
            settings=settings,
        )
        report = require_accepted(validation)
        if current.pdf_mode == "facturx":
            pdf = render_pdf(snapshot, xml=xml)
            hybrid = validate_hybrid(pdf, xml, settings, jar=jar)
        else:
            pdf = render_pdf(snapshot)
            hybrid = None
        hashes = {
            "xml_sha256": hashlib.sha256(xml).hexdigest(),
            "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
            "report_sha256": hashlib.sha256(report.encode("utf-8")).hexdigest(),
        }
        evidence = {
            "provenance": "issued",
            "syntax": current.xml_syntax,
            "profile": current.xml_profile,
            "profile_identifier": validation.profile,
            "pdf_mode": current.pdf_mode,
            "validation": validation.evidence,
            "weasyprint": version("weasyprint"),
            **hashes,
        }
        if current.xml_syntax == "cii":
            evidence["drafthorse"] = version("drafthorse")
        if hybrid:
            # Independent confirmation, in this process, that the XML inside the
            # issued PDF is the document the validator accepted. It replaces a second
            # validator run over bytes already proven identical.
            if hybrid.evidence.get("attachment_sha256") != hashes["xml_sha256"]:
                raise ValidationError(
                    _("The embedded invoice does not match the validated document.")
                )
            evidence["hybrid"] = {
                **hybrid.evidence,
                "report_sha256": hashlib.sha256(
                    hybrid.report.encode("utf-8")
                ).hexdigest(),
                "embedded_matches_validated": True,
            }

        now = timezone.now()
        # Written before the row is marked finalized, so a storage failure leaves a
        # draft rather than an invoice pointing at files that do not exist.
        store_artifacts(
            current,
            xml=xml,
            pdf=pdf,
            validation_report=report.encode("utf-8"),
            hybrid_report=hybrid.report.encode("utf-8") if hybrid else None,
        )
        models.QuerySet.update(
            XRechnungInvoice.objects.using(using).filter(pk=current.pk),
            status=XRechnungInvoice.Status.FINALIZED,
            xml=current.xml.name,
            pdf=current.pdf.name,
            validation_report=current.validation_report.name,
            validator_version=VALIDATOR_LABEL,
            **hashes,
            evidence=evidence,
            hybrid_report=current.hybrid_report.name,
            finalized_at=now,
            updated_at=now,
        )
        current.refresh_from_db()
        # Announced only once the transaction commits, and only for an invoice
        # this call actually issued: the early return above means a repeated
        # finalization does not look like a second issuance.
        send_after_commit(
            invoice_finalized, XRechnungInvoice, using=using, invoice=current
        )
        return current
