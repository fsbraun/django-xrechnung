"""Operations on invoices, each one complete and in its own transaction.

The calculations and checks these build on live in ``django_xrechnung.rules``.
They are imported here as well, so ``services.calculate_totals`` and
``services.validate_invoice`` keep working where existing code uses them.
"""

import copy
import hashlib
from importlib.metadata import version

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, router, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .models import recalculate_invoice, recalculate_line  # noqa: F401  (re-exported)
from .rules import (  # noqa: F401  (re-exported: public before the split)
    CENT,
    MAX_AMOUNT,
    Totals,
    apply_totals,
    buyer_vat_check,
    calculate_totals,
    german_iban,
    line_adjustments,
    line_amount,
    money,
    validate_invoice,
)


def create_invoice(**values):
    """Create a draft from seller defaults, with explicit values taking precedence.

    Deprecated: use ``create_draft``, which also takes a seller profile's
    defaults and validates the draft. This keeps its old behaviour until it is
    removed in 0.6: defaults from ``SELLER_DEFAULTS`` only, even for an invoice
    with a seller, and no validation.
    """
    import warnings

    from .defaults import get_seller_defaults
    from .models import XRechnungInvoice

    warnings.warn(
        "create_invoice() is deprecated and will be removed in 0.6; use "
        "create_draft(values), which also applies the seller profile's defaults.",
        DeprecationWarning,
        stacklevel=2,
    )
    return XRechnungInvoice.objects.create(**(get_seller_defaults() | values))


class StaleDraft(Exception):
    """The draft changed since the caller last read it.

    ``invoice`` is the draft as it is now, so the caller can show what changed.
    """

    def __init__(self, invoice):
        self.invoice = invoice
        super().__init__("stale draft")


# Set by the app, never by a caller: the lifecycle, the issued documents and their
# evidence, the calculated totals, and the bookkeeping timestamps. ``owner`` is
# here too, because only a trusted caller may choose it, and only on creation.
PROTECTED_FIELDS = frozenset(
    {
        "status",
        "owner",
        "xml",
        "pdf",
        "validation_report",
        "hybrid_report",
        "validator_version",
        "xml_sha256",
        "pdf_sha256",
        "report_sha256",
        "evidence",
        "finalized_at",
        "net_amount",
        "tax_amount",
        "total_amount",
        "created_at",
        "updated_at",
    }
)

RELATIONS = ("seller", "series", "preceding_invoice")


def _draft_values(values, *, allow_owner=False):
    """Check field names and turn relations into the ``_id`` values a model takes.

    A relation may be given as an instance or a primary key, under its name or its
    ``_id`` attribute. Unknown and protected names are refused with their names.
    """
    from .models import XRechnungInvoice

    values = dict(values)
    for name in (*RELATIONS, "owner"):
        if name in values:
            value = values.pop(name)
            values[f"{name}_id"] = getattr(value, "pk", value)
    known = {
        field.attname
        for field in XRechnungInvoice._meta.concrete_fields
        if field.editable and not field.primary_key
    } | {"output_format"}
    protected = PROTECTED_FIELDS - ({"owner"} if allow_owner else set())
    refused = sorted(
        name
        for name in values
        if name not in known or name.removesuffix("_id") in protected
    )
    if refused:
        raise ValidationError(
            _("These fields cannot be set on a draft: %(names)s.")
            % {"names": ", ".join(refused)}
        )
    return values


def create_draft(values, *, actor=None, using=None):
    """Create and save an invoice draft from ``values``.

    With an ``actor``, act as that user: they need the ``CREATE`` permissions, may
    only reference sellers, series and invoices they may use, and own the draft.
    Without one, this is trusted code, as with the models, and may set ``owner``.

    The draft starts from seller defaults, the one rule every way of creating a
    draft follows: the seller profile's when ``values`` names a seller, otherwise
    the ``SELLER_DEFAULTS`` setting. Explicit values win, blank strings included,
    and the defaults are copied once, so later changes to a profile or the setting
    never reach an existing draft.
    """
    from . import policy
    from .defaults import get_seller_defaults
    from .models import SellerProfile, XRechnungInvoice

    if actor is not None:
        policy.require(actor, policy.CREATE)
    values = _draft_values(values, allow_owner=actor is None)
    if values.get("invoice_type", "380") != "380" or values.get("preceding_invoice_id"):
        raise ValidationError(
            {
                "invoice_type": _(
                    "Create credit notes and corrected invoices with "
                    "create_adjustment, which copies the invoice they adjust."
                )
            }
        )
    using = using or router.db_for_write(XRechnungInvoice)
    if actor is not None:
        # Before any profile is read: a seller the actor may not use contributes
        # nothing, not even its defaults.
        policy.check_references(actor, values, using=using)
        values["owner_id"] = actor.pk
    seller = None
    if values.get("seller_id") is not None:
        seller = SellerProfile.objects.using(using).filter(pk=values["seller_id"]).first()
    values = get_seller_defaults(seller) | values
    with transaction.atomic(using=using):
        invoice = XRechnungInvoice(**values)
        invoice._state.db = using
        invoice.full_clean()
        invoice.save(using=using)
    return invoice


def update_draft(invoice, values, *, actor=None, expected_updated_at=None):
    """Change fields of a draft, as one locked operation.

    ``invoice`` is an invoice or its primary key. The draft is locked for the
    rest of the transaction before anything is checked, so the freshness check,
    the permission check and the write see the same row, and a concurrent update
    waits rather than slipping in between.

    With ``expected_updated_at``, the write happens only if the draft has not
    changed since: otherwise ``StaleDraft`` is raised, carrying the current draft.

    With an ``actor``, act as that user: they need the ``EDIT`` permissions, must
    be able to see the draft, and may only reference what they may use. An
    invoice they cannot see raises ``PermissionDenied``, whether it exists or not.
    """
    from . import policy

    using = _draft_database(invoice)
    if actor is not None:
        policy.require(actor, policy.EDIT)
    values = _draft_values(values)
    with transaction.atomic(using=using):
        current = _locked_draft(invoice, using, actor, expected_updated_at)
        # What kind of document this is, and which invoice it adjusts, are fixed
        # when the draft is created: create_adjustment copied that invoice.
        changed = [
            name
            for name in ("invoice_type", "preceding_invoice_id")
            if name in values and values[name] != getattr(current, name)
        ]
        if changed:
            raise ValidationError(
                {
                    name.removesuffix("_id"): _(
                        "The document type and the invoice it adjusts cannot be "
                        "changed on a draft."
                    )
                    for name in changed
                }
            )
        if actor is not None:
            policy.check_references(actor, values, using=using)
        for name, value in values.items():
            setattr(current, name, value)
        current.full_clean()
        current.save(using=using)
    return current


def replace_lines(
    invoice, lines, *, actor=None, expected_updated_at=None, source_type=""
):
    """Replace all lines of a draft, as one locked operation.

    ``lines`` is anything ``line_sources.materialize_lines`` accepts: ``SourceLine``
    values, or an object with ``get_invoice_lines()``. The draft is locked and
    checked exactly as in ``update_draft``; then its lines and their allowances
    are replaced and the totals recalculated, all or nothing. Returns the draft
    with its new totals.

    With an ``actor``, the ``EDIT`` permissions are enough: lines are part of the
    invoice, and editing them is editing the invoice.
    """
    from . import policy
    from .line_sources import materialize_lines

    using = _draft_database(invoice)
    if actor is not None:
        policy.require(actor, policy.EDIT)
    with transaction.atomic(using=using):
        current = _locked_draft(invoice, using, actor, expected_updated_at)
        materialize_lines(
            current, lines, source_type=source_type, replace=True, using=using
        )
    current.refresh_from_db(using=using)
    return current


def _draft_database(invoice):
    from .models import XRechnungInvoice

    state = getattr(invoice, "_state", None)
    return (state and state.db) or router.db_for_write(XRechnungInvoice)


def _locked_draft(invoice, using, actor, expected_updated_at):
    """Lock the draft, then check it in an order that leaks nothing.

    Call inside a transaction. Visibility comes first, so neither a stale
    timestamp nor a finalized status tells an actor anything about a draft they
    cannot see; freshness comes next, then whether it is still a draft.
    """
    from . import policy
    from .models import XRechnungInvoice

    pk = getattr(invoice, "pk", invoice)
    current = (
        XRechnungInvoice.objects.using(using).select_for_update().filter(pk=pk).first()
    )
    if current is None:
        if actor is not None:
            raise PermissionDenied
        raise XRechnungInvoice.DoesNotExist(pk)
    if actor is not None:
        policy.require(actor, policy.EDIT, current)
    if expected_updated_at is not None and current.updated_at != expected_updated_at:
        raise StaleDraft(current)
    if current.status == XRechnungInvoice.Status.FINALIZED:
        raise ValidationError(_("Finalized invoices cannot be edited."))
    return current


def check_buyer_vat_id(invoice, *, actor=None):
    """Check the draft's buyer VAT ID with the configured service and store the result.

    Opt-in: without the ``VAT_ID_CHECK`` setting this raises ImproperlyConfigured,
    because a check sends the VAT IDs to a service outside this application. The
    call happens outside any transaction, so a slow service holds no lock. The
    result is stored only if the buyer VAT ID did not change meanwhile, and it is
    copied into the evidence when the invoice is issued.
    """
    from django.core.exceptions import ImproperlyConfigured
    from django.utils.module_loading import import_string

    from .config import config
    from .countries import vat_id_error
    from .models import XRechnungInvoice
    from .vies import VatCheckUnavailable

    path = config.get("VAT_ID_CHECK")
    if not path:
        raise ImproperlyConfigured(
            "Set VAT_ID_CHECK to a check function, for example "
            "'django_xrechnung.vies.check_vat_id', to check VAT IDs."
        )
    check = import_string(path) if isinstance(path, str) else path
    using = _draft_database(invoice)
    with transaction.atomic(using=using):
        current = _locked_draft(invoice, using, actor, None)
    vat_id = current.buyer_vat_id.strip()
    if not vat_id:
        raise ValidationError({"buyer_vat_id": _("There is no buyer VAT ID to check.")})
    message = vat_id_error(vat_id)
    if message:
        raise ValidationError({"buyer_vat_id": message})
    try:
        result = check(vat_id, requester_vat_id=current.supplier_vat_id.strip())
    except VatCheckUnavailable as exc:
        raise ValidationError(
            _("The VAT ID could not be checked now: %(reason)s")
            % {"reason": exc}
        ) from exc
    record = {
        "vat_id": vat_id,
        "valid": bool(result["valid"]),
        "checked_at": timezone.now().isoformat(),
        "service": path if isinstance(path, str) else getattr(path, "__qualname__", ""),
        **{
            key: str(result.get(key) or "")
            for key in ("name", "address", "request_identifier")
        },
    }
    with transaction.atomic(using=using):
        current = _locked_draft(invoice, using, actor, None)
        if current.buyer_vat_id.strip() != vat_id:
            raise ValidationError(
                _("The buyer VAT ID changed during the check. Check it again.")
            )
        # A plain update: the check is evidence, not an edit of the draft, so it
        # neither moves updated_at nor goes through the draft's save().
        models.QuerySet.update(
            XRechnungInvoice.objects.using(using).filter(pk=current.pk),
            buyer_vat_check=record,
        )
    if isinstance(invoice, XRechnungInvoice):
        invoice.buyer_vat_check = record
    return record


def create_adjustment(
    source,
    *,
    invoice_number,
    invoice_date,
    invoice_type,
    adjustment_reason,
    actor=None,
):
    """Copy a persisted finalized invoice into a new credit/correction draft.

    The only way to create a credit note (381) or corrected invoice (384):
    ``create_draft`` makes ordinary invoices. ``source`` is the invoice being
    adjusted, or its primary key. Amounts remain positive. Credit drafts require
    explicit refund payment instructions.

    Without an ``actor`` this is trusted code. With one, act as that user: they
    need the ``ADJUST`` permissions, and ``source`` must be an invoice they may
    adjust; one they may not, and one that does not exist, both raise
    ``PermissionDenied``.
    """
    from . import policy
    from .models import (
        XRechnungCashDiscount,
        XRechnungInvoice,
        XRechnungLineAllowanceCharge,
        XRechnungLineItem,
    )

    if actor is not None:
        policy.require(actor, policy.ADJUST)
    using = _draft_database(source)
    with transaction.atomic(using=using):
        candidates = XRechnungInvoice.objects.using(using)
        if actor is not None:
            candidates = candidates.adjustable_by(actor)
        source = candidates.filter(pk=getattr(source, "pk", source)).first()
        if source is None and actor is not None:
            raise PermissionDenied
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


def finalize_invoice(invoice, *, actor=None):
    """Validate and store XML/PDF atomically. Repeated calls return the same artifacts.

    ``invoice`` is an invoice or its primary key. Without an ``actor`` this is
    trusted code. With one, act as that user: they need the ``FINALIZE``
    permissions and must be able to see the invoice, checked on the locked row
    before anything else, including before an already finalized invoice is
    returned. An invoice they cannot see, or one that does not exist, raises
    ``PermissionDenied``. No remote service receives invoice data.
    """
    from . import policy
    from .artifacts import store_artifacts
    from .cii import PROFILES, render_cii, require_cii
    from .config import config
    from .hooks import (
        invoice_finalized,
        invoice_finalizing,
        send_after_commit,
        send_blocking,
    )
    from .hybrid import preflight, validate_hybrid
    from .models import XRechnungInvoice
    from .numbering import assign_number
    from .pdf import render_pdf
    from .signing import get_signer, reference_name, sign_detached
    from .snapshot import freeze_invoice
    from .ubl import render_ubl
    from .validation import require_accepted, validate_generated, validator_label

    if not isinstance(invoice, (XRechnungInvoice, int)) or isinstance(invoice, bool):
        raise ValidationError(_("Only outbound invoice drafts can be finalized."))
    if actor is not None:
        policy.require(actor, policy.FINALIZE)

    using = _draft_database(invoice)
    with transaction.atomic(using=using):
        current = (
            XRechnungInvoice.objects.using(using)
            .select_for_update()
            .filter(pk=getattr(invoice, "pk", invoice))
            .first()
        )
        if current is None:
            if actor is not None:
                raise PermissionDenied
            raise XRechnungInvoice.DoesNotExist(getattr(invoice, "pk", invoice))
        if actor is not None:
            policy.require(actor, policy.FINALIZE, current)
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
        jar = preflight(settings) if current.pdf_mode == "facturx" else None
        # Likewise the signing key: a wrong password or an expired certificate
        # should cost nothing, not a validator run.
        signer = get_signer(settings)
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
        # The buyer VAT ID check, when there is one for the ID this invoice names:
        # the seller's proof for a reverse-charge or intra-community supply.
        vat_check = buyer_vat_check(current)
        if vat_check:
            evidence["buyer_vat_check"] = vat_check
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
                "embedded_matches_validated": True,
            }
            if hybrid.report is not None:
                evidence["hybrid"]["report_sha256"] = hashlib.sha256(
                    hybrid.report.encode("utf-8")
                ).hexdigest()
        # Last, over the exact bytes validated and embedded above. Detached, so the
        # XML and every hash of it stay as they are.
        signature = None
        if signer:
            signature, evidence["signature"] = sign_detached(
                xml,
                signer=signer,
                reference=reference_name(current),
                description=f"Invoice {current.invoice_number}",
            )

        now = timezone.now()
        # Written before the row is marked finalized, so a storage failure leaves a
        # draft rather than an invoice pointing at files that do not exist.
        store_artifacts(
            current,
            xml=xml,
            pdf=pdf,
            validation_report=report.encode("utf-8"),
            hybrid_report=(
                hybrid.report.encode("utf-8")
                if hybrid and hybrid.report is not None
                else None
            ),
            signature=signature,
        )
        models.QuerySet.update(
            XRechnungInvoice.objects.using(using).filter(pk=current.pk),
            status=XRechnungInvoice.Status.FINALIZED,
            xml=current.xml.name,
            pdf=current.pdf.name,
            validation_report=current.validation_report.name,
            validator_version=validator_label(validation.evidence),
            **hashes,
            evidence=evidence,
            hybrid_report=current.hybrid_report.name,
            signature=current.signature.name,
            signature_sha256=evidence["signature"]["sha256"] if signature else "",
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
