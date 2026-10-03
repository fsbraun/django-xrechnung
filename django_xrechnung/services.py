"""Calculations and the transaction that turns a draft into a finished invoice."""

import copy
import hashlib
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from importlib.metadata import version

from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .vat import REASON_CATEGORIES

CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("9999999999.99")


def money(value):
    try:
        with localcontext() as context:
            context.prec = 40
            amount = Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
        if not amount.is_finite() or abs(amount) > MAX_AMOUNT:
            raise ValueError
        return amount
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationError(_("Amount exceeds the supported invoice range.")) from exc


def german_iban(value):
    """Whether this is a well-formed German IBAN, checksum included."""
    value = (value or "").strip()
    if not re.fullmatch(r"DE[0-9]{20}", value):
        return False
    return int(value[4:] + "1314" + value[2:4]) % 97 == 1


def line_adjustments(line):
    """Return the line's (allowance, charge) sums, as BT-136 and BT-141 totals.

    An unsaved line has no reverse manager to query, and a frozen snapshot carries
    its own tuple, so both answer zero rather than touching the database.
    """
    rows = getattr(line, "allowance_charges", None)
    if rows is None:
        return Decimal("0"), Decimal("0")
    if hasattr(rows, "all"):
        # A reverse manager. An unsaved line cannot have related rows yet, and
        # asking would raise; a frozen snapshot carries a plain tuple instead and
        # must never take this branch, or its allowances would silently vanish.
        if getattr(line, "pk", None) is None:
            return Decimal("0"), Decimal("0")
        rows = rows.all()
    allowances = sum((row.amount for row in rows if not row.is_charge), Decimal("0"))
    charges = sum((row.amount for row in rows if row.is_charge), Decimal("0"))
    return allowances, charges


def line_amount(line):
    """The line net amount, BT-131: quantity times price, less allowances, plus charges."""
    try:
        with localcontext() as context:
            context.prec = 40
            gross = money(Decimal(line.quantity) * Decimal(line.unit_price))
            allowances, charges = line_adjustments(line)
            return money(gross - Decimal(allowances) + Decimal(charges))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationError(
            _("Quantity and unit price must be finite decimal numbers.")
        ) from exc


@dataclass(frozen=True)
class Totals:
    net: Decimal
    tax: Decimal
    payable: Decimal
    # (category, rate, taxable amount, VAT amount)
    breakdown: tuple
    # BT-112, net plus VAT, before anything already paid. Equal to ``payable`` on an
    # invoice with no prepaid or rounding amount, which is why it did not exist
    # before those were supported.
    tax_inclusive: Decimal = Decimal("0")
    prepaid: Decimal = Decimal("0")
    rounding: Decimal = Decimal("0")


def calculate_totals(lines, prepaid=Decimal("0"), rounding=Decimal("0")):
    """Totals for these lines, less anything prepaid, plus a rounding adjustment.

    ``prepaid`` and ``rounding`` are invoice-level (BT-113/BT-114) and default to
    zero, so a caller that only has lines still gets the same answer as before.
    Neither touches the VAT breakdown: paying early does not change what is owed in
    tax, it changes what is left to transfer.
    """
    with localcontext() as context:
        context.prec = 40
        groups = {}
        for line in lines:
            key = (line.tax_category, Decimal(line.tax_rate))
            groups[key] = groups.get(key, Decimal("0")) + line_amount(line)
        breakdown = tuple(
            (category, rate, money(amount), money(amount * rate / Decimal("100")))
            for (category, rate), amount in sorted(groups.items())
        )
        net = money(sum((row[2] for row in breakdown), Decimal("0")))
        tax = money(sum((row[3] for row in breakdown), Decimal("0")))
        tax_inclusive = money(net + tax)
        prepaid = money(prepaid or Decimal("0"))
        rounding = money(rounding or Decimal("0"))
        payable = money(tax_inclusive - prepaid + rounding)
        return Totals(
            net,
            tax,
            payable,
            breakdown,
            tax_inclusive=tax_inclusive,
            prepaid=prepaid,
            rounding=rounding,
        )


def apply_totals(invoice, totals):
    invoice.net_amount = totals.net
    invoice.tax_amount = totals.tax
    invoice.total_amount = totals.payable


def recalculate_line(line, using):
    """Recompute one line's net amount. Caller must hold the parent invoice lock."""
    from .models import XRechnungLineItem

    # Read the allowances back rather than trusting a cache filled before the write.
    line = (
        XRechnungLineItem.objects.using(using)
        .prefetch_related("allowance_charges")
        .get(pk=line.pk)
    )
    line.line_total = line_amount(line)
    models.QuerySet.update(
        XRechnungLineItem.objects.using(using).filter(pk=line.pk),
        line_total=line.line_total,
    )
    return line


def recalculate_invoice(invoice, using):
    """Caller must hold the parent invoice lock."""
    lines = invoice.line_items.using(using).prefetch_related("allowance_charges").all()
    apply_totals(
        invoice,
        calculate_totals(lines, invoice.prepaid_amount, invoice.rounding_amount),
    )
    updated = models.QuerySet.update(
        type(invoice).objects.using(using).filter(pk=invoice.pk, status="draft"),
        net_amount=invoice.net_amount,
        tax_amount=invoice.tax_amount,
        total_amount=invoice.total_amount,
        updated_at=timezone.now(),
    )
    if not updated:
        raise ValidationError(_("Finalized invoices cannot be recalculated."))


def validate_invoice(invoice, lines):
    """Validate the deliberately narrow supported business scenario."""
    invoice.full_clean()
    errors = {}
    if invoice.service_date is None:
        errors["service_date"] = _("Supply the actual delivery or service date.")
    if not invoice.invoice_number:
        # Reported while the draft is edited, not only when issuing fails: a draft
        # that can neither be numbered by hand nor by a series is stuck.
        from .numbering import series_for

        if series_for(invoice) is None:
            errors["invoice_number"] = _(
                "Supply an invoice number, or give the invoice a seller with a "
                "default number series."
            )
    if not invoice.supplier_vat_id.strip() and not invoice.supplier_identifier.strip():
        errors["supplier_identifier"] = (
            _("A seller identifier is required when no VAT ID is supplied (BR-CO-26).")
        )
    for instance in [invoice, *lines]:
        for field in instance._meta.fields:
            value = getattr(instance, field.attname)
            if (
                field.editable
                and isinstance(value, str)
                and re.search(
                    r"[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]",
                    value,
                )
            ):
                errors[field.name] = (
                    _("Remove characters that cannot be represented in XML.")
                )
    required = [
        "buyer_reference",
        "supplier_name",
        "supplier_street",
        "supplier_city",
        "supplier_postcode",
        "supplier_contact_name",
        "supplier_contact_phone",
        "supplier_contact_email",
        "supplier_endpoint",
        "buyer_name",
        "buyer_street",
        "buyer_city",
        "buyer_postcode",
        "buyer_endpoint",
    ]
    # The transfer account is required only when the invoice asks to be paid by
    # transfer; a direct debit or card payment names different details below.
    if invoice.payment_means_code == "58":
        required.append("payment_account")
    for field in required:
        if not getattr(invoice, field).strip():
            errors[field] = _("Required to finalize an XRechnung invoice.")
    if not (invoice.supplier_vat_id.strip() or invoice.supplier_tax_id.strip()):
        errors["supplier_vat_id"] = (
            _("Supply a seller VAT ID or national tax registration number.")
        )
    for field in ("supplier_vat_id", "buyer_vat_id"):
        value = getattr(invoice, field)
        if value and not re.fullmatch(r"DE[0-9]{9}", value):
            errors[field] = _("Enter a German VAT ID: DE followed by nine digits.")
    for field in ("supplier_postcode", "buyer_postcode"):
        if not re.fullmatch(r"[0-9]{5}", getattr(invoice, field)):
            errors[field] = _("Enter a five-digit German postal code.")
    if not invoice.due_date and not invoice.payment_terms.strip():
        errors["due_date"] = _("Supply a due date or payment terms.")
    if invoice.due_date and invoice.due_date < invoice.invoice_date:
        errors["due_date"] = _("Due date must not precede the invoice date.")
    # Which payment details are required follows from the payment means, so an
    # invoice cannot promise a direct debit and then supply a transfer account.
    means = invoice.payment_means_code
    if means == "58":
        # First release supports domestic SEPA payments with German IBANs.
        if not german_iban(invoice.payment_account):
            errors["payment_account"] = _("Enter a valid German IBAN without spaces.")
    elif means == "59":
        if not invoice.mandate_reference.strip():
            errors["mandate_reference"] = _(
                "A direct debit needs the mandate reference (BT-89)."
            )
        if not invoice.creditor_identifier.strip():
            errors["creditor_identifier"] = _(
                "A direct debit needs the creditor identifier (BT-90)."
            )
        if not german_iban(invoice.debited_account):
            errors["debited_account"] = _(
                "Enter the German IBAN to be debited, without spaces (BT-91)."
            )
    elif means == "48":
        if not invoice.card_account_number.strip():
            errors["card_account_number"] = _(
                "A card payment needs the masked card number (BT-87)."
            )
    if not lines:
        errors["line_items"] = _("At least one invoice line is required.")
    categories = {line.tax_category for line in lines}
    # Which categories need the seller to state a reason, established against the
    # official validator; see django_xrechnung.vat for the table and rule IDs.
    if categories & set(REASON_CATEGORIES):
        if not invoice.tax_exemption_reason.strip():
            errors["tax_exemption_reason"] = _(
                "Supply a reason for the exempt, intra-community or export lines "
                "(BR-E-10, BR-IC-10, BR-G-10)."
            )
    elif invoice.tax_exemption_reason.strip():
        errors["tax_exemption_reason"] = _(
            "Remove the exemption reason: there are no exempt, intra-community or "
            "export lines. Zero-rated (Z) lines must not carry one (BR-Z-10)."
        )
    if "AE" in categories and not invoice.buyer_vat_id.strip():
        errors["buyer_vat_id"] = (
            _("A buyer VAT ID is required for reverse charge (BR-AE-02).")
        )
    if "K" in categories:
        if not invoice.buyer_vat_id.strip():
            errors["buyer_vat_id"] = _(
                "A buyer VAT ID is required for an intra-community supply (BR-IC-02)."
            )
        if not invoice.has_delivery_address:
            # BR-IC-12: an intra-community supply has to say where the goods went.
            errors["delivery_city"] = _(
                "An intra-community supply needs a delivery address (BR-IC-12)."
            )
    for line in lines:
        try:
            line.full_clean()
        except ValidationError as exc:
            errors[f"line_{line.position}"] = exc.messages
        if line.tax_category == "S" and line.tax_rate not in {
            Decimal("7"),
            Decimal("19"),
        }:
            errors[f"line_{line.position}_tax"] = (
                _("Only standard-rated German VAT at 7 or 19 percent is supported.")
            )
        elif line.tax_category != "S" and line.tax_rate != Decimal("0"):
            errors[f"line_{line.position}_tax"] = _(
                "Only standard-rated lines carry a rate; every other category "
                "must have a zero VAT rate."
            )
        if not line.description.strip():
            errors[f"line_{line.position}_description"] = (
                _("An item or service name is required.")
            )
        if line.line_total != line_amount(line):
            errors[f"line_{line.position}_total"] = (
                _("Stored line total is inconsistent; save the line again.")
            )
        for index, row in enumerate(line.allowance_charges.all(), start=1):
            label = f"line_{line.position}_{'charge' if row.is_charge else 'allowance'}_{index}"
            try:
                row.full_clean()
            except ValidationError as exc:
                errors[label] = exc.messages
        # BR-CO-10 holds by construction, but a line that nets out below zero is not
        # something this app knows how to express in any of its target syntaxes.
        if line.line_total < 0:
            errors[f"line_{line.position}_allowances"] = _(
                "Allowances cannot exceed the line amount; the line net would be negative."
            )
    totals = calculate_totals(lines, invoice.prepaid_amount, invoice.rounding_amount)
    if (invoice.net_amount, invoice.tax_amount, invoice.total_amount) != (
        totals.net,
        totals.tax,
        totals.payable,
    ):
        errors["total_amount"] = (
            _("Stored totals do not reconcile with the invoice lines.")
        )
    if totals.payable <= 0:
        # A separate key: totals that do not reconcile and totals that are not
        # positive are different problems, and the second must not hide the first.
        errors["total_amount_positive"] = (
            _("The invoice payable amount must be positive.")
        )
    instalments = (
        list(invoice.instalments.all()) if getattr(invoice, "pk", None) else []
    )
    if instalments:
        scheduled = money(sum((row.amount for row in instalments), Decimal("0")))
        if scheduled != totals.payable:
            # A schedule that does not add up to the amount due is worse than none:
            # the recipient reads it as instructions and pays the wrong total.
            errors["instalments"] = _(
                "The instalments add up to %(scheduled)s, but %(payable)s is payable."
            ) % {"scheduled": scheduled, "payable": totals.payable}
    discounts = (
        list(invoice.cash_discounts.all()) if getattr(invoice, "pk", None) else []
    )
    if discounts and invoice.invoice_type == "381":
        errors["cash_discounts"] = _("A credit note cannot offer a cash discount.")
    for row in discounts:
        label = f"cash_discount_{row.days}"
        try:
            row.full_clean()
        except ValidationError as exc:
            errors[label] = exc.messages
            continue
        if row.base_amount is not None and row.base_amount > totals.payable:
            errors[label] = _(
                "The discount base of %(base)s exceeds the payable %(payable)s."
            ) % {"base": row.base_amount, "payable": totals.payable}
        elif invoice.due_date and isinstance(invoice.invoice_date, date):
            if invoice.invoice_date + timedelta(days=row.days) > invoice.due_date:
                errors[label] = _(
                    "The discount period of %(days)s days ends after the due date."
                ) % {"days": row.days}
    if invoice.xml_profile == "xrechnung_3":
        # BR-DE-18 reads every line that starts with #, and everything between two
        # #s, as cash discount syntax, wherever it appears in the payment terms.
        texts = [invoice.payment_terms, *(row.note for row in instalments)]
        if any(
            re.search(r"(^|\n)\s*#|#.*#", text or "", re.MULTILINE) for text in texts
        ):
            errors["payment_terms"] = _(
                "XRechnung reserves # in the payment terms for cash discounts "
                "(BR-DE-18). Remove it, and record a discount as a cash discount."
            )
    if totals.prepaid > totals.tax_inclusive:
        # Said plainly, because "payable must be positive" above does not explain
        # which of the two amounts the sender should look at.
        errors["prepaid_amount"] = _(
            "The prepaid amount cannot exceed the invoice total including VAT."
        )
    if errors:
        raise ValidationError(errors)
    return totals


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
