"""WeasyPrint PDF generated from the same invoice data as the UBL serializer."""

from django.template.loader import render_to_string
from django.utils import translation

from .codelists import unit_label
from .snapshot import freeze_invoice
from .vat import PDF_LABELS, exemption_details


class PDFUnavailable(Exception):
    """WeasyPrint or its native rendering dependencies are unavailable."""


def _no_external_resources(url, *args, **kwargs):
    # The bundled template uses inline CSS and system fonts only.
    raise ValueError("External resources are disabled for invoice PDFs.")


def _render_html(invoice, rows, totals):
    """Build the HTML. Called inside translation.override, which is what resolves
    the lazy labels into the document's language."""
    return render_to_string(
        "django_xrechnung/invoice_pdf.html",
        {
            "invoice": invoice,
            "lines": rows,
            "net": f"{totals.net:.2f}",
            "payable": f"{totals.payable:.2f}",
            "tax_inclusive": f"{totals.tax_inclusive:.2f}",
            # Shown only when they exist, so an ordinary invoice reads as before.
            "prepaid": f"{totals.prepaid:.2f}" if totals.prepaid else None,
            "rounding": f"{totals.rounding:.2f}" if totals.rounding else None,
            "discounts": [
                {
                    "pay_by": row.pay_by,
                    "percentage": f"{row.percentage:.2f}",
                    "base": (
                        f"{row.base_amount:.2f}" if row.base_amount is not None else None
                    ),
                    "amount": f"{row.amount:.2f}",
                    "payable": f"{row.payable:.2f}",
                }
                for row in invoice.cash_discounts
            ],
            "taxes": [
                {
                    "category": category,
                    "label": PDF_LABELS.get(category, category),
                    **exemption_details(invoice, category),
                    "rate": f"{rate:.2f}",
                    "taxable": f"{taxable:.2f}",
                    "amount": f"{tax:.2f}",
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

    rows = []
    for line in lines:
        rows.append(
            {
                "position": line.position,
                "description": line.description,
                "quantity": f"{line.quantity:.3f}",
                "unit_code": line.unit_code,
                "unit_label": unit_label(line.unit_code),
                "unit_price": f"{line.unit_price:.6f}".rstrip("0").rstrip("."),
                "tax_rate": f"{line.tax_rate:.2f}",
                "tax_category": line.tax_category,
                "tax_label": PDF_LABELS.get(line.tax_category, line.tax_category),
                "net": f"{line.line_total:.2f}",
                "allowance_charges": [
                    {
                        "is_charge": row.is_charge,
                        "label": row.reason or row.reason_code,
                        # The reader sees what was taken off, so an allowance is
                        # shown negative even though BT-136 is always positive.
                        "amount": f"{row.amount if row.is_charge else -row.amount:.2f}",
                    }
                    for row in line.allowance_charges
                ],
            }
        )
    # Under the document's own language, never the active one: a PDF re-rendered
    # by a reader whose browser asks for English must still be the document that
    # was issued. Labels below are lazy, so this is what resolves them.
    with translation.override(getattr(invoice, "document_locale", None) or "de"):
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
