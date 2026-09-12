"""Exercise the runnable project with an installed wheel, outside the checkout.

Run: /path/to/installed/python tests/example_smoke.py
Requires KOSIT_HOME and JAVA_BIN, as does installed_smoke.py.
"""

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="xrechnung-example-") as directory:
    work = Path(directory) / "example"
    shutil.copytree(
        root / "example",
        work,
        ignore=shutil.ignore_patterns("var", "__pycache__", ".env"),
    )
    # Exercise normal host configuration while accommodating slower test runners.
    timeout = int(os.environ.get("XRECHNUNG_TEST_VALIDATOR_TIMEOUT", "60"))
    (work / "pyproject.toml").write_text(
        f"[tool.django-xrechnung]\nVALIDATOR_TIMEOUT = {timeout}\n"
        f"[tool.django-xrechnung.INBOUND_LIMITS]\nseconds = {timeout}\n"
    )
    environment = os.environ | {
        "DJANGO_SECRET_KEY": secrets.token_urlsafe(50),
        "EXAMPLE_DATA_DIR": str(Path(directory) / "data"),
        "DJANGO_SETTINGS_MODULE": "demo.settings",
    }
    environment.pop("PYTHONPATH", None)

    def manage(*args, success=True):
        result = subprocess.run(
            [sys.executable, "manage.py", *args],
            cwd=work,
            env=environment,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if success:
            assert result.returncode == 0, result.stdout + result.stderr
        else:
            assert result.returncode != 0, result.stdout
        return result

    manage("check")
    manage("migrate", "--noinput")
    failure = manage("create_demo_invoice", "--owner", "demo-admin", success=False)
    assert "active superuser" in failure.stderr
    # Test setup supplies an account; the fixture command never creates one.
    manage(
        "shell",
        "-c",
        "from django.contrib.auth import get_user_model; get_user_model().objects.create_superuser('demo-admin', 'demo@example.org', None)",
    )
    result = manage("create_demo_invoice", "--owner", "demo-admin")
    assert "finalized 226.00" in result.stdout
    duplicate = manage("create_demo_invoice", "--owner", "demo-admin", success=False)
    assert "already exists" in duplicate.stderr
    # Verify the actual project URLconf, templates, permissions, and downloaded bytes.
    manage(
        "shell",
        "-c",
        """
import sys
from pathlib import Path
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
import django_xrechnung
from django_xrechnung.models import XRechnungInvoice
from demo.wsgi import application
assert application is not None
assert Path(django_xrechnung.__file__).is_relative_to(Path(sys.prefix))
assert XRechnungInvoice.objects.count() == 1
invoice = XRechnungInvoice.objects.get(invoice_number="INV-DEMO-001")
assert invoice.status == "finalized" and invoice.total_amount == 226
assert invoice.validation_report and invoice.validator_version
client = Client(HTTP_HOST="localhost")
assert client.get(f"/xrechnung/api/invoices/{invoice.pk}/xml/").status_code == 401
client.force_login(get_user_model().objects.get(username="demo-admin"))
assert client.get("/admin/").status_code == 200
assert client.get("/xrechnung/").status_code == 200
assert client.get(f"/xrechnung/invoice/{invoice.pk}/").status_code == 200
for suffix, expected in [("xml", invoice.xml_content.encode()), ("pdf", invoice.pdf_content)]:
    response = client.get(f"/xrechnung/api/invoices/{invoice.pk}/{suffix}/")
    # Downloads stream from storage, so the body is not on .content.
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == expected
    assert (settings.DATA_DIR / "invoices" / f"invoice-{invoice.pk}.{suffix}").read_bytes() == expected
assert invoice.pdf_content.startswith(b"%PDF-")
""",
    )
print(
    "Runnable example: migration, existing-user fixture, KoSIT, PDF, admin, protected downloads and duplicate rejection passed against the installed wheel."
)
