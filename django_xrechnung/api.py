"""Writable JSON endpoints for creating, editing and issuing drafts.

Plain Django views, like the read endpoints beside them, so adding a REST framework
is not forced on a host that does not already use one.

Three properties this module exists to guarantee, none of which a serializer gives
you for free:

**Only declared fields can be written.** ``WRITABLE_FIELDS`` is an explicit list,
not "every editable field minus a few". A field added to the model later is
therefore *not* writable until someone puts it here on purpose. Amounts, status,
artifacts, hashes and evidence are not on the list and never will be: they are
calculated or produced by issuance, and a request that could set them could lie
about what was issued.

**A stale edit is refused, not applied.** A client sends the ``updated_at`` it
last saw; if the invoice has moved on, the write is rejected with 409 rather than
overwriting whatever changed in between.

**A retried request does not act twice.** Send ``Idempotency-Key`` and a replay
returns the original result instead of creating a second invoice. Finalization is
already idempotent by construction — it returns the existing artifacts — so the key
matters most for creation.
"""

import json
from functools import wraps

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, router, transaction
from django.http import JsonResponse
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from . import policy
from .services import StaleDraft

# Every field a request may set on a draft. Deliberately a list rather than a
# subtraction: a new model field stays unwritable until it is added here, which is
# the safe direction for an API to fail in.
WRITABLE_FIELDS = frozenset(
    {
        "seller",
        "series",
        "invoice_number",
        "invoice_date",
        "service_date",
        "due_date",
        "payment_terms",
        "invoice_type",
        "preceding_invoice",
        "adjustment_reason",
        "tax_exemption_reason",
        "tax_exemption_code",
        "buyer_reference",
        "order_reference",
        "sales_order_reference",
        "contract_reference",
        "project_reference",
        "despatch_advice_reference",
        "receiving_advice_reference",
        "tender_reference",
        "delivery_name",
        "delivery_location_id",
        "delivery_street",
        "delivery_postcode",
        "delivery_city",
        "delivery_country",
        "supplier_name",
        "supplier_tax_id",
        "supplier_vat_id",
        "supplier_identifier",
        "supplier_street",
        "supplier_city",
        "supplier_postcode",
        "supplier_country",
        "supplier_contact_name",
        "supplier_contact_phone",
        "supplier_contact_email",
        "supplier_endpoint",
        "supplier_endpoint_scheme",
        "buyer_name",
        "buyer_tax_id",
        "buyer_vat_id",
        "buyer_street",
        "buyer_city",
        "buyer_postcode",
        "buyer_country",
        "buyer_endpoint",
        "buyer_endpoint_scheme",
        "payment_means_code",
        "payment_account",
        "payment_account_name",
        "mandate_reference",
        "creditor_identifier",
        "debited_account",
        "card_account_number",
        "card_holder_name",
        "currency",
        "tax_currency",
        "tax_exchange_rate",
        "prepaid_amount",
        "rounding_amount",
        "output_format",
    }
)

# What a line may carry. Line totals are calculated, so they are not here.
WRITABLE_LINE_FIELDS = frozenset(
    {
        "position",
        "description",
        "quantity",
        "unit_code",
        "unit_price",
        "tax_category",
        "tax_rate",
        "supply",
        "source_id",
        "source_version",
    }
)


def _error(message, status, **extra):
    return JsonResponse({"error": message, **extra}, status=status)


def api(action):
    """Authenticate, authorise and return JSON for whatever goes wrong.

    CSRF is deliberately *not* exempted. These are session-authenticated endpoints
    reached from a browser or a host's own server-side code, and turning the
    protection off would make every logged-in user's session a write capability for
    any page that can reach this one.
    """

    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return _error(_("Authentication required"), 401)
            if not request.user.is_active:
                return _error(_("Invoice permission required"), 403)
            if not policy.allowed(request.user, action):
                return _error(_("Invoice permission required"), 403)
            try:
                response = view(request, *args, **kwargs)
            except PermissionDenied:
                # Deliberately the same shape as "not found": whether an invoice
                # exists is itself information about someone else's data.
                return _error(_("Not found"), 404)
            except ValidationError as exc:
                return _error(
                    _("The request was rejected."),
                    400,
                    detail=getattr(exc, "message_dict", None) or exc.messages,
                )
            response["Cache-Control"] = "private, no-store"
            return response

        return wrapped

    return decorate


def _payload(request):
    if request.content_type and "json" not in request.content_type:
        raise ValidationError(_("Send application/json."))
    try:
        data = json.loads(request.body or b"{}")
    except ValueError as exc:
        raise ValidationError(_("The request body is not valid JSON.")) from exc
    if not isinstance(data, dict):
        raise ValidationError(_("The request body must be a JSON object."))
    return data


def _checked(data, allowed, *, what):
    """Reject anything not declared writable, naming the offending keys."""
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ValidationError(
            _("These %(what)s fields cannot be written: %(names)s.")
            % {"what": what, "names": ", ".join(unknown)}
        )
    return data


def _parsed(parse, value):
    """``parse(value)``, or None for anything that is not a real date.

    Django's parsers return None for malformed text but raise ``ValueError`` for
    well-formed impossible dates such as 2026-02-30. Both are the caller's
    mistake, so both get the same field error rather than a server error.
    """
    if not isinstance(value, str):
        return None
    try:
        return parse(value)
    except ValueError:
        return None


def _expected_updated_at(data):
    """Take ``expected_updated_at`` out of the body and parse it, if sent."""
    expected = data.pop("expected_updated_at", None)
    if expected is None:
        return None
    parsed = _parsed(parse_datetime, expected)
    if parsed is None:
        raise ValidationError(
            _("expected_updated_at must be an ISO 8601 timestamp.")
        )
    # Compared to the microsecond, because that is what the API hands out.
    return parsed


def _stale(stale):
    return _error(
        _("The invoice changed since you last read it."),
        409,
        updated_at=stale.invoice.updated_at.isoformat(),
    )


def _serialize(invoice):
    from .views import serialize_invoice

    data = serialize_invoice(invoice)
    # The token a client sends back to prove it is editing what it last read.
    data["updated_at"] = invoice.updated_at.isoformat()
    return data


def _once(request, operation, act):
    """Run ``act`` at most once per Idempotency-Key. Returns (invoice, created).

    The key is claimed first, in the same transaction as the work. A concurrent
    request with the same key blocks on the claim until the first commits, then
    finds it taken and returns the first request's invoice instead of acting
    again; if the first one fails, its claim rolls back with it and the key is
    free. A stored invoice is only handed back to a user who may still see it.
    """
    from .models import ApiRequestKey

    key = request.headers.get("Idempotency-Key", "").strip()
    if not key:
        return act(), True
    if len(key) > 200:
        raise ValidationError(_("Idempotency-Key is too long."))
    using = router.db_for_write(ApiRequestKey)
    claim = {"user": request.user, "key": key, "operation": operation}
    try:
        with transaction.atomic(using=using):
            claimed = ApiRequestKey.objects.using(using).create(**claim)
            invoice = act()
            claimed.invoice = invoice
            claimed.save(using=using, update_fields=["invoice"])
        return invoice, True
    except IntegrityError:
        previous = ApiRequestKey.objects.using(using).filter(**claim).first()
        if previous is None or previous.invoice_id is None:
            # Not a used key: the work itself failed. Report that, not a replay.
            raise
    policy.require(request.user, policy.VIEW, previous.invoice)
    return previous.invoice, False


def _created(invoice, created):
    # 201 for a new invoice, 200 for the same request arriving again.
    return JsonResponse(_serialize(invoice), status=201 if created else 200)


@require_POST
@api(policy.CREATE)
def create_draft(request):
    """Create a draft. Send Idempotency-Key to make a retry safe."""
    from .models import XRechnungInvoice
    from .services import create_draft as create

    data = _payload(request)
    values = _checked(data, WRITABLE_FIELDS, what="invoice")
    if values.get("invoice_type", "380") != "380" or "preceding_invoice" in values:
        raise ValidationError(
            {
                "invoice_type": _(
                    "Create credit notes and corrected invoices with POST "
                    "api/invoices/<id>/adjust/, on the invoice they adjust."
                )
            }
        )
    using = router.db_for_write(XRechnungInvoice)
    return _created(
        *_once(request, "create", lambda: create(values, actor=request.user, using=using))
    )


# What an adjustment request may carry: everything else is copied from the
# invoice being adjusted, which is the point of adjusting rather than creating.
ADJUSTMENT_FIELDS = frozenset(
    {"invoice_number", "invoice_date", "invoice_type", "adjustment_reason"}
)


@require_POST
@api(policy.ADJUST)
def adjust(request, pk):
    """Create a credit note or corrected invoice for invoice ``pk``.

    The draft copies the invoice's parties and lines; review and finalize it as
    any other. Send Idempotency-Key to make a retry safe.
    """
    from .services import create_adjustment

    data = _payload(request)
    values = _checked(data, ADJUSTMENT_FIELDS, what="adjustment")
    missing = sorted(ADJUSTMENT_FIELDS - set(values))
    if missing:
        raise ValidationError(
            _("These adjustment fields are required: %(names)s.")
            % {"names": ", ".join(missing)}
        )
    invoice_date = _parsed(parse_date, values["invoice_date"])
    if invoice_date is None:
        raise ValidationError({"invoice_date": _("Send the date as YYYY-MM-DD.")})
    return _created(
        *_once(
            request,
            "adjust",
            lambda: create_adjustment(
                pk,
                invoice_number=values["invoice_number"],
                invoice_date=invoice_date,
                invoice_type=values["invoice_type"],
                adjustment_reason=values["adjustment_reason"],
                actor=request.user,
            ),
        )
    )


@require_http_methods(["PATCH"])
@api(policy.EDIT)
def update_draft(request, pk):
    """Change declared fields on a draft, refusing a stale edit."""
    from .services import update_draft as update

    data = _payload(request)
    expected = _expected_updated_at(data)
    values = _checked(data, WRITABLE_FIELDS, what="invoice")
    try:
        invoice = update(pk, values, actor=request.user, expected_updated_at=expected)
    except StaleDraft as stale:
        return _stale(stale)
    return JsonResponse(_serialize(invoice), status=200)


@require_http_methods(["PUT"])
@api(policy.EDIT)
def replace_lines(request, pk):
    """Replace a draft's lines wholesale, which is the only safe shape here.

    Editing lines one at a time over HTTP invites a half-applied invoice: the
    client cannot see the totals it is steering towards until it stops. Sending the
    whole set makes each request a complete, checkable statement.
    """
    from .line_sources import SourceLine
    from .services import replace_lines as replace

    data = _payload(request)
    expected = _expected_updated_at(data)
    lines = data.get("lines")
    if not isinstance(lines, list):
        raise ValidationError(_('Send {"lines": [...]}.'))
    sources = []
    for entry in lines:
        if not isinstance(entry, dict):
            raise ValidationError(_("Each line must be a JSON object."))
        checked = _checked(entry, WRITABLE_LINE_FIELDS, what="line")
        checked.pop("position", None)  # position follows the order sent
        try:
            sources.append(SourceLine(**checked))
        except TypeError as exc:
            raise ValidationError(
                _("A line is missing a required field: %(error)s") % {"error": exc}
            ) from exc
    try:
        invoice = replace(
            pk, sources, actor=request.user, expected_updated_at=expected, source_type="api"
        )
    except StaleDraft as stale:
        return _stale(stale)
    return JsonResponse(_serialize(invoice), status=200)


@require_POST
@api(policy.EDIT)
def check_vat_id(request, pk):
    """Check the draft's buyer VAT ID with the configured service (opt-in)."""
    from django.core.exceptions import ImproperlyConfigured

    from .services import check_buyer_vat_id

    try:
        result = check_buyer_vat_id(pk, actor=request.user)
    except ImproperlyConfigured:
        return _error(_("No VAT ID check is configured."), 501)
    return JsonResponse(result, status=200)


@require_POST
@api(policy.FINALIZE)
def finalize(request, pk):
    """Issue a draft. Already idempotent: a second call returns the same artifacts."""
    from .pdf import PDFUnavailable
    from .services import finalize_invoice
    from .validation import ValidatorUnavailable

    try:
        finished = finalize_invoice(pk, actor=request.user)
    except (ValidatorUnavailable, PDFUnavailable) as exc:
        # An operator problem, not something the caller can fix by changing data.
        return _error(str(exc), 503)
    return JsonResponse(_serialize(finished), status=200)
