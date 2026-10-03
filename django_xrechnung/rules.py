"""Business rules without side effects: amounts, totals and what may be issued.

The domain layer. Nothing here writes to the database or decides who is asking;
it calculates and judges. ``django_xrechnung.services`` builds the operations on
top of it, and models call it to keep their stored totals right. Validation reads
related rows (a draft's instalments, its number series) but never changes them.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

from django.core.exceptions import ValidationError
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
