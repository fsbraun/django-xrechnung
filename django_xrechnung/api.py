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
from django.db import router, transaction
from django.http import JsonResponse
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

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
        "source_id",
        "source_version",
    }
)


def _error(message, status, **extra):
    return JsonResponse({"error": message, **extra}, status=status)


def api(*permissions):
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
            for permission in permissions:
                if not request.user.has_perm(permission):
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


def _relations(values):
    """Turn declared foreign-key ids into the ``_id`` attributes a model takes."""
    for name in ("seller", "series", "preceding_invoice"):
        if name in values:
            values[f"{name}_id"] = values.pop(name)
    return values


def _check_references(user, values):
    """Refuse a seller, series or preceding invoice the user may not use.

    The admin offers only these same querysets as choices. A reference that does
    not exist and one that belongs to someone else get the same answer, so the
    response cannot be used to find out which ids exist.
    """
    from .models import InvoiceNumberSeries, SellerProfile, XRechnungInvoice

    usable = {
        "seller_id": (
            SellerProfile.objects.usable_by(user),
            _("Select a seller you may issue invoices for."),
        ),
        "series_id": (
            InvoiceNumberSeries.objects.usable_by(user),
            _("Select a number series you may use."),
        ),
        "preceding_invoice_id": (
            XRechnungInvoice.objects.adjustable_by(user),
            _("Select a finalized invoice you may adjust."),
        ),
    }
    errors = {}
    for attname, (queryset, message) in usable.items():
        value = values.get(attname)
        if value is None:
            continue
        try:
            allowed = queryset.filter(pk=value).exists()
        except (TypeError, ValueError, ValidationError):
            allowed = False
        if not allowed:
            errors[attname.removesuffix("_id")] = message
    if errors:
        raise ValidationError(errors)


def _require_fresh(invoice, data):
    """Refuse a write based on a version of the invoice that has since changed."""
    expected = data.pop("expected_updated_at", None)
    if expected is None:
        return
    parsed = parse_datetime(expected) if isinstance(expected, str) else None
    if parsed is None:
        raise ValidationError(
            _("expected_updated_at must be an ISO 8601 timestamp.")
        )
    # Compared to the microsecond, because that is what the API hands out.
    if invoice.updated_at != parsed:
        raise StaleEdit(invoice)


class StaleEdit(Exception):
    """The invoice changed since the client last read it."""

    def __init__(self, invoice):
        self.invoice = invoice
        super().__init__("stale edit")


def _serialize(invoice):
    from .views import serialize_invoice

    data = serialize_invoice(invoice)
    # The token a client sends back to prove it is editing what it last read.
    data["updated_at"] = invoice.updated_at.isoformat()
    return data


def _replay(request, operation):
    """Return (key, previous invoice) for an Idempotency-Key, if it was used before."""
    from .models import ApiRequestKey

    key = request.headers.get("Idempotency-Key", "").strip()
    if not key:
        return "", None
    if len(key) > 200:
        raise ValidationError(_("Idempotency-Key is too long."))
    previous = ApiRequestKey.objects.filter(
        user=request.user, key=key, operation=operation
    ).first()
    return key, previous.invoice if previous else None


def _remember(key, operation, request, invoice):
    from .models import ApiRequestKey

    if key:
        ApiRequestKey.objects.get_or_create(
            user=request.user,
            key=key,
            operation=operation,
            defaults={"invoice": invoice},
        )


@require_POST
@api("django_xrechnung.add_xrechnunginvoice", "django_xrechnung.view_xrechnunginvoice")
def create_draft(request):
    """Create a draft. Send Idempotency-Key to make a retry safe."""
    from .models import XRechnungInvoice

    data = _payload(request)
    key, previous = _replay(request, "create")
    if previous is not None:
        # The same request arriving twice, not a second invoice.
        return JsonResponse(_serialize(previous), status=200)

    values = _relations(_checked(data, WRITABLE_FIELDS, what="invoice"))
    _check_references(request.user, values)
    using = router.db_for_write(XRechnungInvoice)
    with transaction.atomic(using=using):
        invoice = XRechnungInvoice(owner=request.user, **values)
        invoice._state.db = using
        invoice.full_clean()
        invoice.save(using=using)
        _remember(key, "create", request, invoice)
    return JsonResponse(_serialize(invoice), status=201)


@require_http_methods(["PATCH"])
@api(
    "django_xrechnung.change_xrechnunginvoice",
    "django_xrechnung.view_xrechnunginvoice",
)
def update_draft(request, pk):
    """Change declared fields on a draft, refusing a stale edit."""
    from .models import XRechnungInvoice

    data = _payload(request)
    using = router.db_for_write(XRechnungInvoice)
    try:
        with transaction.atomic(using=using):
            invoice = (
                XRechnungInvoice.objects.using(using)
                .visible_to(request.user)
                .filter(pk=pk)
                .first()
            )
            if invoice is None:
                raise PermissionDenied
            _require_fresh(invoice, data)
            values = _relations(_checked(data, WRITABLE_FIELDS, what="invoice"))
            _check_references(request.user, values)
            for name, value in values.items():
                setattr(invoice, name, value)
            invoice.full_clean()
            invoice.save(using=using)
    except StaleEdit as stale:
        return _error(
            _("The invoice changed since you last read it."),
            409,
            updated_at=stale.invoice.updated_at.isoformat(),
        )
    return JsonResponse(_serialize(invoice), status=200)


@require_http_methods(["PUT"])
@api(
    "django_xrechnung.change_xrechnunginvoice",
    "django_xrechnung.view_xrechnunginvoice",
)
def replace_lines(request, pk):
    """Replace a draft's lines wholesale, which is the only safe shape here.

    Editing lines one at a time over HTTP invites a half-applied invoice: the
    client cannot see the totals it is steering towards until it stops. Sending the
    whole set makes each request a complete, checkable statement.
    """
    from .line_sources import SourceLine, materialize_lines
    from .models import XRechnungInvoice

    data = _payload(request)
    lines = data.get("lines")
    if not isinstance(lines, list):
        raise ValidationError(_('Send {"lines": [...]}.'))
    using = router.db_for_write(XRechnungInvoice)
    try:
        with transaction.atomic(using=using):
            invoice = (
                XRechnungInvoice.objects.using(using)
                .visible_to(request.user)
                .filter(pk=pk)
                .first()
            )
            if invoice is None:
                raise PermissionDenied
            _require_fresh(invoice, data)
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
                        _("A line is missing a required field: %(error)s")
                        % {"error": exc}
                    ) from exc
            materialize_lines(invoice, sources, source_type="api", replace=True)
    except StaleEdit as stale:
        return _error(
            _("The invoice changed since you last read it."),
            409,
            updated_at=stale.invoice.updated_at.isoformat(),
        )
    invoice.refresh_from_db()
    return JsonResponse(_serialize(invoice), status=200)


@require_POST
@api(
    "django_xrechnung.finalize_xrechnunginvoice",
    "django_xrechnung.change_xrechnunginvoice",
    "django_xrechnung.view_xrechnunginvoice",
)
def finalize(request, pk):
    """Issue a draft. Already idempotent: a second call returns the same artifacts."""
    from .models import XRechnungInvoice
    from .pdf import PDFUnavailable
    from .services import finalize_invoice
    from .validation import ValidatorUnavailable

    using = router.db_for_write(XRechnungInvoice)
    invoice = (
        XRechnungInvoice.objects.using(using)
        .visible_to(request.user)
        .filter(pk=pk)
        .first()
    )
    if invoice is None:
        raise PermissionDenied
    try:
        finished = finalize_invoice(invoice)
    except (ValidatorUnavailable, PDFUnavailable) as exc:
        # An operator problem, not something the caller can fix by changing data.
        return _error(str(exc), 503)
    return JsonResponse(_serialize(finished), status=200)
