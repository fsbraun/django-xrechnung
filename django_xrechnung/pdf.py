"""WeasyPrint PDF generated from the same invoice data as the UBL serializer."""

from django.template.loader import render_to_string
from django.utils import translation
from django.utils.translation import pgettext_lazy

from .codelists import unit_label
from .languages import address_lines, amount, day, figure, percent
from .snapshot import freeze_invoice
from .vat import PDF_LABELS, exemption_details

# The heading and title of the document, by invoice type code (BT-3).
DOCUMENT_TITLES = {
    "380": pgettext_lazy("invoice PDF", "Invoice"),
    "381": pgettext_lazy("invoice PDF", "Credit note"),
    "384": pgettext_lazy("invoice PDF", "Corrected invoice"),
}


class PDFUnavailable(Exception):
    """WeasyPrint or its native rendering dependencies are unavailable."""


def _no_external_resources(url, *args, **kwargs):
    # The bundled template uses inline CSS and system fonts only.
    raise ValueError("External resources are disabled for invoice PDFs.")


def _render_html(invoice, rows, totals):
    """Build the HTML. Called inside translation.override, which is what resolves
    the lazy labels, and the number and date formats, into the document's language."""

    def country_name(prefix):
        # The snapshot carries the display name as a (lazy) value, not a method.
        name = getattr(invoice, f"get_{prefix}_country_display")
        return name() if callable(name) else name

    def party(prefix):
        return address_lines(
            getattr(invoice, f"{prefix}_street"),
            getattr(invoice, f"{prefix}_postcode"),
            getattr(invoice, f"{prefix}_city"),
            getattr(invoice, f"{prefix}_country"),
            country_name(prefix),
        )

    delivery = []
    if invoice.has_delivery_address:
        delivery = address_lines(
            invoice.delivery_street,
            invoice.delivery_postcode,
            invoice.delivery_city,
            invoice.delivery_country,
            # Named only when it is not where the buyer is.
            country_name("delivery")
            if invoice.delivery_country != invoice.buyer_country
            else "",
        )
    preceding = getattr(invoice, "preceding_invoice", None)
    return render_to_string(
        "django_xrechnung/invoice_pdf.html",
        {
            "invoice": invoice,
            "title": DOCUMENT_TITLES.get(invoice.invoice_type, DOCUMENT_TITLES["380"]),
            "supplier_address": party("supplier"),
            "buyer_address": party("buyer"),
            "delivery_address": delivery,
            "dates": {
                "invoice": day(invoice.invoice_date),
                "service": day(invoice.service_date),
                "due": day(invoice.due_date),
                "preceding": day(preceding.invoice_date) if preceding else "",
            },
            "lines": rows,
            "net": amount(totals.net),
            "payable": amount(totals.payable),
            "tax_inclusive": amount(totals.tax_inclusive),
            # Shown only when they exist, so an ordinary invoice reads as before.
            "prepaid": amount(totals.prepaid) if totals.prepaid else None,
            "rounding": amount(totals.rounding) if totals.rounding else None,
            # Article 230: the VAT also in the currency the seller accounts in.
            "tax_accounting": (
                amount(invoice.tax_in_accounting_currency)
                if invoice.tax_in_accounting_currency is not None
                else None
            ),
            "exchange_rate": (
                figure(invoice.tax_exchange_rate)
                if invoice.tax_exchange_rate is not None
                else None
            ),
            "discounts": [
                {
                    "pay_by": day(row.pay_by),
                    "percentage": percent(row.percentage),
                    "base": (
                        amount(row.base_amount) if row.base_amount is not None else None
                    ),
                    "amount": amount(row.amount),
                    "payable": amount(row.payable),
                }
                for row in invoice.cash_discounts
            ],
            "taxes": [
                {
                    "category": category,
                    "label": PDF_LABELS.get(category, category),
                    **exemption_details(invoice, category),
                    "rate": percent(rate),
                    "taxable": amount(taxable),
                    "amount": amount(tax),
                }
                for category, rate, taxable, tax in totals.breakdown
            ],
        },
    )


def render_pdf(invoice, lines=None, totals=None, *, xml=None):
    invoice = freeze_invoice(invoice, lines, totals)
    lines, totals = invoice.lines, invoice.totals
    try:
        from weasyprint import HTML
    except (ImportError, OSError) as exc:
        raise PDFUnavailable(
            "PDF rendering is unavailable. Install WeasyPrint and its Pango dependencies."
        ) from exc

    # Under the document's own language, never the active one: a PDF re-rendered
    # by a reader whose browser asks for English must still be the document that
    # was issued. Labels are lazy and numbers are formatted here, so this is what
    # puts both into the document's language.
    with translation.override(getattr(invoice, "document_locale", None) or "de"):
        rows = [
            {
                "position": line.position,
                "description": line.description,
                "quantity": figure(line.quantity, most=3),
                "unit_code": line.unit_code,
                "unit_label": unit_label(line.unit_code),
                "unit_price": figure(line.unit_price, places=2),
                "tax_rate": percent(line.tax_rate),
                "tax_category": line.tax_category,
                "tax_label": PDF_LABELS.get(line.tax_category, line.tax_category),
                "net": amount(line.line_total),
                "allowance_charges": [
                    {
                        "is_charge": row.is_charge,
                        "label": row.reason or row.reason_code,
                        # The reader sees what was taken off, so an allowance is
                        # shown negative even though BT-136 is always positive.
                        "amount": amount(row.amount if row.is_charge else -row.amount),
                    }
                    for row in line.allowance_charges
                ],
            }
            for line in lines
        ]
        html = _render_html(invoice, rows, totals)
    document = HTML(string=html, url_fetcher=_no_external_resources)
    if invoice.pdf_mode == "facturx":
        from weasyprint import Attachment

        from .hybrid import metadata

        if not xml:
            raise ValueError("Hybrid PDF rendering requires validated CII bytes.")
        rendered = document.render()
        rendered.metadata.attachments = [
            Attachment(
                string=xml,
                name="factur-x.xml",
                relationship="Alternative",
                url_fetcher=_no_external_resources,
            )
        ]
        rendered.metadata.xmp_metadata = [metadata()]
        return rendered.write_pdf(pdf_variant="pdf/a-3b")
    return document.write_pdf()
