"""Run with the installed [hybrid] extra, outside the checkout."""

import hashlib
import os
import runpy
from datetime import date
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

# Reuse the base wheel's complete Django installation and issued source invoice.
context = runpy.run_path(str(Path(__file__).with_name("installed_smoke.py")))

from django.conf import settings  # noqa: E402

from django_xrechnung.services import create_adjustment, finalize_invoice  # noqa: E402

settings.DJANGO_XRECHNUNG = {
    **settings.DJANGO_XRECHNUNG,
    "VERAPDF_JAR": os.environ["VERAPDF_JAR"],
}
for profile, mode in [("xrechnung_3", "plain"), ("facturx_en16931", "facturx")]:
    draft = create_adjustment(
        context["invoice"],
        invoice_number=f"INSTALLED-{profile}",
        invoice_date=date(2026, 9, 10),
        invoice_type="384",
        adjustment_reason="Installed output verification",
    )
    draft.due_date = date(2026, 10, 10)
    draft.xml_syntax, draft.xml_profile, draft.pdf_mode = "cii", profile, mode
    draft.save()
    invoice = finalize_invoice(draft)
    xml, pdf = invoice.xml_content.encode(), bytes(invoice.pdf_content)
    assert invoice.xml_sha256 == hashlib.sha256(xml).hexdigest()
    assert invoice.pdf_sha256 == hashlib.sha256(pdf).hexdigest()
    assert invoice.evidence["validation"]
    assert invoice.evidence["profile"] == profile
    if mode == "facturx":
        assert PdfReader(BytesIO(pdf)).attachments["factur-x.xml"] == [xml]
        assert invoice.hybrid_report
        assert invoice.evidence["hybrid"]["embedded_matches_validated"] is True
        assert invoice.evidence["hybrid"]["attachment_sha256"] == invoice.xml_sha256
        assert invoice.evidence["hybrid"]["verapdf"] == "1.30.2"
print(
    "Installed hybrid extra: CII XRechnung and Factur-X issuance, hashes, extracted XML and veraPDF passed."
)
