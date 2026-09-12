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
        "django.contrib.admin",
        "django.contrib.sessions",
        "django.contrib.messages",
        "django.contrib.auth",
        "django.contrib.contenttypes",
        "django_xrechnung",
    ],
    DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
    ALLOWED_HOSTS=["testserver"],
    ROOT_URLCONF=__name__,
    MIDDLEWARE=[
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
    ],
    TEMPLATES=[
        {
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "APP_DIRS": True,
            "OPTIONS": {
                "context_processors": [
                    "django.contrib.auth.context_processors.auth",
                    "django.contrib.messages.context_processors.messages",
                ]
            },
        }
    ],
    DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
    DJANGO_XRECHNUNG={
        "KOSIT_HOME": os.environ["KOSIT_HOME"],
        "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
        "VALIDATOR_TIMEOUT": int(os.environ.get("XRECHNUNG_TEST_VALIDATOR_TIMEOUT", "60")),
        "INBOUND_LIMITS": {"seconds": int(os.environ.get("XRECHNUNG_TEST_VALIDATOR_TIMEOUT", "60"))},
    },
)
django.setup()

from django.contrib import admin  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import path, reverse  # noqa: E402

import django_xrechnung  # noqa: E402
from django_xrechnung.artifacts import read_artifact  # noqa: E402
from django_xrechnung.inbound import create_inbox, ingest_document  # noqa: E402

urlpatterns = [path("admin/", admin.site.urls)]

assert Path(django_xrechnung.__file__).is_relative_to(Path(sys.prefix))
call_command("migrate", verbosity=0)
user = get_user_model().objects.create_superuser("smoke", "smoke@example.org", "test")
inbox = create_inbox(user=user, name="Installed hybrid")
corpus = Path(__file__).parent / "fixtures" / "inbound"
original = (corpus / "hybrid.pdf").read_bytes()
receipt, created = ingest_document(inbox.pk, original, user=user)
assert created and read_artifact(receipt.original) == original
attempt = receipt.latest_attempt
assert attempt.validation_state == "accepted", attempt.findings
assert read_artifact(attempt.extracted_xml) == (corpus / "en16931.xml").read_bytes()
assert (
    attempt.extracted_xml_sha256
    == hashlib.sha256(read_artifact(attempt.extracted_xml)).hexdigest()
)
assert attempt.evidence["facturx_version"] == "6.8"
assert attempt.report
assert attempt.parsing_state == attempt.reconciliation_state == "accepted"
assert attempt.parsed["supplier"]["name"]
call_command(
    "receive_document", user="smoke", inbox=inbox.pk, file=corpus / "hybrid.pdf"
)
assert receipt.attempts.count() == 1
client = Client()
client.force_login(user)
review = client.get(reverse("admin:xrechnung_receipt", args=[receipt.pk]))
assert review.status_code == 200
assert b"Lieferant GmbH" in review.content
assert b"Matches" in review.content
assert client.get(reverse("admin:xrechnung_upload")).status_code == 200
print(
    "Installed inbound extra: PDF extraction, CII validation/parsing/reconciliation, command and admin review passed."
)
