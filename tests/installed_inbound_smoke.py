"""Run after installing the wheel with [inbound], outside the checkout."""

import hashlib
import os
import sys
from pathlib import Path

import django
from django.conf import settings

settings.configure(
    SECRET_KEY="installed-inbound-smoke",
    INSTALLED_APPS=[
        "django.contrib.auth",
        "django.contrib.contenttypes",
        "django_xrechnung",
    ],
    DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
    DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
    DJANGO_XRECHNUNG={
        "KOSIT_HOME": os.environ["KOSIT_HOME"],
        "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
    },
)
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.management import call_command  # noqa: E402

import django_xrechnung  # noqa: E402
from django_xrechnung.inbound import create_inbox, ingest_document  # noqa: E402

assert Path(django_xrechnung.__file__).is_relative_to(Path(sys.prefix))
call_command("migrate", verbosity=0)
user = get_user_model().objects.create_superuser("smoke", "smoke@example.org", "test")
inbox = create_inbox(user=user, name="Installed hybrid")
corpus = Path(__file__).parent / "fixtures" / "inbound"
original = (corpus / "hybrid.pdf").read_bytes()
receipt, created = ingest_document(inbox.pk, original, user=user)
assert created and bytes(receipt.original) == original
attempt = receipt.latest_attempt
assert attempt.validation_state == "accepted", attempt.findings
assert bytes(attempt.extracted_xml) == (corpus / "en16931.xml").read_bytes()
assert (
    attempt.extracted_xml_sha256
    == hashlib.sha256(bytes(attempt.extracted_xml)).hexdigest()
)
assert attempt.evidence["facturx_version"] == "6.8"
assert attempt.report
print(
    "Installed inbound extra: PDF extraction, CII profile validation and retained evidence passed."
)
