"""Regenerate the sample invoice the README shows, in docs/_static/sample/.

Renders the README's example as XRechnung UBL with its PDF and as Factur-X CII,
validates both with the pinned rules, and crops the PDF's first page to the
image the README embeds. The date, seller and numbers are fixed, so a run
changes the files only where the rendering itself changed.

Needs a validator installation (``python -m django_xrechnung.kosit DIR``),
``pdftoppm`` (poppler-utils) and Pillow, which WeasyPrint already installs::

    KOSIT_HOME=/opt/kosit python docs/generate_sample.py

Add ``--rules-only`` to the installer and ``VALIDATOR_BACKEND=python`` to the
environment to validate without Java.
"""

import os
import subprocess  # nosec B404
import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import django
from django.conf import settings

SAMPLE = Path(__file__).resolve().parent / "_static" / "sample"
DAY = date(2026, 10, 3)

# The README's example takes the seller from SELLER_DEFAULTS; these are those.
SELLER = {
    "supplier_name": "Example GmbH",
    "supplier_street": "Musterstraße 1",
    "supplier_postcode": "10115",
    "supplier_city": "Berlin",
    "supplier_vat_id": "DE123456789",
    "supplier_contact_name": "Erika Müller",
    "supplier_contact_phone": "+49 30 1234567",
    "supplier_contact_email": "rechnung@example.org",
    "supplier_endpoint": "rechnung@example.org",
    "payment_account": "DE89370400440532013000",
    "payment_account_name": "Example GmbH",
    "payment_terms": "Zahlbar innerhalb von 30 Tagen.",
}

# The image: 758 pixels wide, as the README embeds it at half that, cropped to
# the page's content with a border, without the page footer.
IMAGE_WIDTH = 758
IMAGE_DPI = 102
BORDER = 36


def configure():
    settings.configure(
        # Never serves a request.
        SECRET_KEY="readme-sample",  # nosec B106
        INSTALLED_APPS=[
            "django.contrib.auth",
            "django.contrib.contenttypes",
            "django_xrechnung",
        ],
        DATABASES={
            "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}
        },
        TEMPLATES=[
            {
                "BACKEND": "django.template.backends.django.DjangoTemplates",
                "APP_DIRS": True,
            }
        ],
        MEDIA_ROOT=tempfile.mkdtemp(prefix="xrechnung-sample-"),
        USE_TZ=True,
        LANGUAGE_CODE="de",
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
        DJANGO_XRECHNUNG={
            "KOSIT_HOME": os.environ["KOSIT_HOME"],
            "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
            "VALIDATOR_BACKEND": os.environ.get("VALIDATOR_BACKEND", "auto"),
            "VALIDATOR_TIMEOUT": 180,
            "SELLER_DEFAULTS": SELLER,
        },
    )
    django.setup()


def issue(number, **extra):
    """The README's example, with a fixed date instead of date.today()."""
    from django_xrechnung.line_sources import SourceLine, materialize_lines
    from django_xrechnung.services import create_draft, finalize_invoice

    invoice = create_draft(
        {
            "invoice_number": number,
            "invoice_date": DAY,
            "service_date": DAY,
            "buyer_name": "Beispielverwaltung",
            "buyer_street": "Rathausstraße 2",
            "buyer_postcode": "28195",
            "buyer_city": "Bremen",
            "buyer_endpoint": "eingang@example.org",
            "buyer_reference": "04011000-12345-03",  # Leitweg-ID
            **extra,
        }
    )
    materialize_lines(
        invoice,
        [
            SourceLine(
                description="Beratung",
                quantity=Decimal("2"),
                unit_code="HUR",
                unit_price=Decimal("50"),
            ),
            SourceLine(
                description="Fachbuch",
                unit_price=Decimal("100"),
                tax_rate=Decimal("7"),
            ),
        ],
        source_type="shop.Order",
    )
    finished = finalize_invoice(invoice)
    if finished.status != "finalized":
        sys.exit(f"{number} was not issued: {finished.status}")
    return finished


def picture(pdf, target):
    """Crop the PDF's first page to its content, without the page footer."""
    from PIL import Image

    with tempfile.TemporaryDirectory() as directory:
        page = Path(directory) / "page"
        # Fixed arguments on a file this script wrote.
        subprocess.run(  # nosec B603 B607
            ["pdftoppm", "-r", str(IMAGE_DPI), "-png", "-f", "1", "-l", "1",
             str(pdf), str(page)],
            check=True,
        )
        image = Image.open(next(Path(directory).glob("page*.png"))).convert("RGBA")
    grey = image.convert("L")
    pixels = grey.load()
    width, height = grey.size
    rows = [y for y in range(height) if any(pixels[x, y] < 250 for x in range(width))]
    # The body ends where the gap before the footer begins.
    end = next(
        rows[i] for i in range(len(rows) - 1) if rows[i + 1] - rows[i] > 40
    )
    columns = [
        x for x in range(width)
        if any(pixels[x, y] < 250 for y in range(rows[0], end + 1))
    ]
    left = columns[0] - (IMAGE_WIDTH - (columns[-1] - columns[0])) // 2
    image.crop((left, rows[0] - BORDER, left + IMAGE_WIDTH, end + BORDER)).save(
        target, optimize=True
    )


def main():
    configure()
    from django.core.management import call_command

    from django_xrechnung.artifacts import read_artifact

    call_command("migrate", verbosity=0)
    SAMPLE.mkdir(parents=True, exist_ok=True)
    ubl = issue("RE-2026-0142")
    (SAMPLE / "xrechnung-ubl.xml").write_bytes(read_artifact(ubl.xml))
    (SAMPLE / "invoice.pdf").write_bytes(read_artifact(ubl.pdf))
    cii = issue("RE-2026-0143", output_format="facturx_cii")
    (SAMPLE / "facturx-cii.xml").write_bytes(read_artifact(cii.xml))
    picture(SAMPLE / "invoice.pdf", SAMPLE / "invoice.png")
    print(f"Wrote {', '.join(sorted(p.name for p in SAMPLE.iterdir()))} to {SAMPLE}")


if __name__ == "__main__":
    main()
