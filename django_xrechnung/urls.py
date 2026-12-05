from django.urls import path

from . import api
from .views import (
    XRechnungInvoiceApiView,
    XRechnungInvoiceDetailView,
    XRechnungInvoiceListView,
    invoice_finalize,
)

app_name = "django_xrechnung"

urlpatterns = [
    # Web views
    path("", XRechnungInvoiceListView.as_view(), name="invoice_list"),
    path(
        "invoice/<int:pk>/", XRechnungInvoiceDetailView.as_view(), name="invoice_detail"
    ),
    path("invoice/<int:pk>/finalize/", invoice_finalize, name="invoice_finalize"),
    # Writable API
    path("api/invoices/create/", api.create_draft, name="api_invoice_create"),
    path("api/invoices/<int:pk>/update/", api.update_draft, name="api_invoice_update"),
    path("api/invoices/<int:pk>/lines/", api.replace_lines, name="api_invoice_lines"),
    path("api/invoices/<int:pk>/adjust/", api.adjust, name="api_invoice_adjust"),
    path(
        "api/invoices/<int:pk>/check-vat-id/",
        api.check_vat_id,
        name="api_invoice_check_vat_id",
    ),
    path(
        "api/invoices/<int:pk>/finalize/",
        api.finalize,
        name="api_invoice_finalize",
    ),
    # API endpoints
    path(
        "api/invoices/",
        XRechnungInvoiceApiView.invoice_list_api,
        name="api_invoice_list",
    ),
    path(
        "api/invoices/<int:pk>/",
        XRechnungInvoiceApiView.invoice_detail_api,
        name="api_invoice_detail",
    ),
    path(
        "api/invoices/<int:pk>/xml/",
        XRechnungInvoiceApiView.invoice_xml_export,
        name="api_invoice_xml",
    ),
    path(
        "api/invoices/<int:pk>/pdf/",
        XRechnungInvoiceApiView.invoice_pdf_export,
        name="api_invoice_pdf",
    ),
    path(
        "api/invoices/<int:pk>/signature/",
        XRechnungInvoiceApiView.invoice_signature_export,
        name="api_invoice_signature",
    ),
]
