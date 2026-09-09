"""WeasyPrint PDF generated from the same invoice data as the UBL serializer."""

from django.template.loader import render_to_string

from .vat import PDF_LABELS, exemption_details


class PDFUnavailable(Exception):
    """WeasyPrint or its native rendering dependencies are unavailable."""


def _no_external_resources(url, *args, **kwargs):
    # The bundled template uses inline CSS and system fonts only.
    raise ValueError("External resources are disabled for invoice PDFs.")


def render_pdf(invoice, lines, totals):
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
                "unit_price": f"{line.unit_price:.6f}".rstrip("0").rstrip("."),
                "tax_rate": f"{line.tax_rate:.2f}",
                "tax_category": line.tax_category,
                "tax_label": PDF_LABELS.get(line.tax_category, line.tax_category),
                "net": f"{line.line_total:.2f}",
            }
        )
    html = render_to_string(
        "django_xrechnung/invoice_pdf.html",
        {
            "invoice": invoice,
            "lines": rows,
            "net": f"{totals.net:.2f}",
            "payable": f"{totals.payable:.2f}",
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
    return HTML(string=html, url_fetcher=_no_external_resources).write_pdf()
