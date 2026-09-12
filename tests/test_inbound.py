import io
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import close_old_connections, transaction
from django.db.models.deletion import ProtectedError

from django_xrechnung.artifacts import read_artifact
from django_xrechnung.inbound import create_inbox, ingest_document, retry_document
from django_xrechnung.inbound_processing import ProcessingFailure, run_bounded
from django_xrechnung.models import Inbox, ReceivedDocument, ValidationAttempt
from django_xrechnung.services import finalize_invoice
from tests.validation_helpers import fake_kosit_home

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def receiver(django_user_model):
    user = django_user_model.objects.create_user(username="receiver")
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="django_xrechnung",
            codename__in=[
                "add_inbox",
                "view_inbox",
                "add_receiveddocument",
                "view_receiveddocument",
                "add_validationattempt",
                "view_validationattempt",
            ],
        )
    )
    return user


@pytest.fixture
def inbox(receiver):
    return create_inbox(user=receiver, name="Purchasing")


def receive(inbox, receiver, data=b"<other/>", **kwargs):
    return ingest_document(inbox.pk, data, user=receiver, **kwargs)


def test_receipt_is_exact_scoped_and_idempotent(inbox, receiver):
    data = b"\xef\xbb\xbf<other>\r\n unchanged </other>"
    doc, created = receive(inbox, receiver, io.BytesIO(data), filename="original.xml")
    again, repeated = receive(inbox, receiver, data, filename="renamed.xml")
    assert created and not repeated and doc.pk == again.pk
    assert read_artifact(doc.original) == data and doc.size == len(data)
    assert again.filename == "original.xml"
    assert doc.attempts.count() == 1
    second = create_inbox(user=receiver, name="Other")
    separate, created = receive(second, receiver, data)
    assert created and separate.pk != doc.pk
    assert doc.latest_attempt.validation_state == "unsupported"
    assert doc.latest_attempt.parsing_state == "not_run"
    assert doc.latest_attempt.reconciliation_state == "not_run"


@pytest.mark.parametrize(
    "data",
    [b"", b"not XML", b"<broken>", b'<!DOCTYPE x [<!ENTITY a "expanded">]><x>&a;</x>'],
)
def test_malformed_or_entities_retained(inbox, receiver, data):
    doc, _ = receive(inbox, receiver, data)
    assert read_artifact(doc.original) == data
    assert doc.latest_attempt.validation_state == "rejected"
    assert doc.latest_attempt.findings


def test_malformed_pdf_retained(inbox, receiver):
    doc, _ = receive(inbox, receiver, b"%PDF-1.7\nunsupported")
    assert doc.latest_attempt.syntax == "pdf"
    assert doc.latest_attempt.validation_state == "rejected"


def test_owner_and_permissions_are_required(inbox, receiver, django_user_model):
    other = django_user_model.objects.create_user(username="other")
    other.user_permissions.set(receiver.user_permissions.all())
    doc, _ = receive(inbox, receiver)
    with pytest.raises(PermissionDenied):
        receive(inbox, other)
    with pytest.raises(PermissionDenied):
        retry_document(doc.pk, user=other)
    assert not ReceivedDocument.objects.visible_to(other).exists()
    assert not ValidationAttempt.objects.visible_to(other).exists()
    receiver.is_active = False
    with pytest.raises(PermissionDenied):
        receive(inbox, receiver)


def test_admission_bounds_before_storage(inbox, receiver, settings):
    settings.DJANGO_XRECHNUNG = {"INBOUND_LIMITS": {"input_bytes": 8}}
    with pytest.raises(ValidationError, match="admission"):
        receive(inbox, receiver, io.BytesIO(b"x" * 9))
    assert not ReceivedDocument.objects.exists()


@pytest.mark.parametrize(
    ("limits", "xml"),
    [
        ({"xml_depth": 2}, b"<a><b><c/></b></a>"),
        ({"expanded_bytes": 8}, b"<a>123456789</a>"),
        (
            {"attachments": 1},
            b"<a><EmbeddedDocumentBinaryObject/><EmbeddedDocumentBinaryObject/></a>",
        ),
    ],
)
def test_processing_limits_preserve_receipt(inbox, receiver, settings, limits, xml):
    settings.DJANGO_XRECHNUNG = {"INBOUND_LIMITS": limits}
    doc, _ = receive(inbox, receiver, xml)
    assert doc.latest_attempt.validation_state == "rejected"
    assert read_artifact(doc.original) == xml


def test_commit_precedes_processor_failure_and_retry_appends(
    inbox, receiver, monkeypatch
):
    def fail(original, settings, limits):
        with ThreadPoolExecutor(1) as pool:

            def committed():
                try:
                    return ReceivedDocument.objects.filter(inbox=inbox).exists()
                finally:
                    close_old_connections()

            assert pool.submit(committed).result()
        raise RuntimeError("failure with secret diagnostics")

    monkeypatch.setattr("django_xrechnung.inbound.process_receipt", fail)
    doc, _ = receive(inbox, receiver)
    first = doc.latest_attempt
    assert first.validation_state == "unavailable"
    assert "secret" not in str(first.findings)
    monkeypatch.undo()
    second = retry_document(doc.pk, user=receiver)
    assert second.pk != first.pk and doc.attempts.count() == 2
    first.refresh_from_db()
    assert first.validation_state == "unavailable"
    assert second.validation_state == "unsupported"


def test_outer_transaction_rejected_before_admission(inbox, receiver):
    with (
        transaction.atomic(),
        pytest.raises(ValidationError, match="enclosing transaction"),
    ):
        receive(inbox, receiver)
    assert not ReceivedDocument.objects.exists()


def test_immutable_evidence_and_no_outbound_finalization(inbox, receiver):
    doc, _ = receive(inbox, receiver)
    attempt = doc.latest_attempt
    for item in (inbox, doc, attempt):
        with pytest.raises(ValidationError):
            item.save()
        with pytest.raises(ValidationError):
            item.delete()
        with pytest.raises(ValidationError):
            type(item).objects.filter(pk=item.pk).delete()
        with pytest.raises(ValidationError):
            type(item).objects.filter(pk=item.pk).update(pk=item.pk)
    with pytest.raises(ProtectedError):
        receiver.delete()
    with pytest.raises(ValidationError, match="Only outbound"):
        finalize_invoice(doc)


def test_evidence_cannot_be_written_in_bulk(inbox, receiver):
    """Bulk paths bypass save(), so each one has to refuse in its own right."""
    doc, _ = receive(inbox, receiver)
    attempt = doc.latest_attempt
    for item in (inbox, doc, attempt):
        manager = type(item).objects
        with pytest.raises(ValidationError, match="with instance.save"):
            manager.bulk_create([item])
        with pytest.raises(ValidationError, match="cannot be updated"):
            manager.bulk_update([item], ["pk"])
        with pytest.raises(ValidationError, match="cannot be deleted"):
            manager.all().delete()
    assert ReceivedDocument.objects.filter(pk=doc.pk).exists()


def test_evidence_is_invisible_to_users_who_are_not_signed_in(inbox, receiver):
    from django.contrib.auth.models import AnonymousUser

    doc, _ = receive(inbox, receiver)
    for model in (Inbox, ReceivedDocument, ValidationAttempt):
        assert not model.objects.visible_to(AnonymousUser()).exists()

    receiver.is_active = False
    receiver.save()
    for model in (Inbox, ReceivedDocument, ValidationAttempt):
        assert not model.objects.visible_to(receiver).exists()
    assert ReceivedDocument.objects.filter(pk=doc.pk).exists()


def test_output_and_time_limits_kill_processors():
    with pytest.raises(ProcessingFailure, match="output"):
        run_bounded(
            [sys.executable, "-c", 'print("x" * 10000)'], seconds=5, output_bytes=32
        )
    with pytest.raises(ProcessingFailure, match="time"):
        run_bounded(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            seconds=0.1,
            output_bytes=32,
        )


def test_descendants_holding_pipes_are_killed_with_the_group():
    # The direct child exits immediately; its grandchild keeps the pipes open and
    # must be killed with the process group rather than outliving the run.
    spawn = (
        "import subprocess, sys;"
        "print(subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(120)']).pid, flush=True)"
    )
    with pytest.raises(ProcessingFailure, match="time"):
        run_bounded([sys.executable, "-c", spawn], seconds=1, output_bytes=1024)
    survivors = subprocess.run(
        ["pgrep", "-f", "import time; time.sleep(120)"], capture_output=True
    )
    assert survivors.stdout == b""


def test_missing_validator_leaves_retryable_receipt(inbox, receiver, settings):
    settings.DJANGO_XRECHNUNG = {"KOSIT_HOME": ""}
    data = Path("tests/fixtures/valid_invoice.xml").read_bytes()
    doc, _ = receive(inbox, receiver, data)
    assert doc.latest_attempt.validation_state == "unavailable"
    assert doc.latest_attempt.processing_state == "failed"
    assert read_artifact(doc.original) == data


@pytest.mark.concurrency
def test_concurrent_duplicate_receipt(inbox, receiver):
    barrier = Barrier(2)

    def submit():
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return receive(inbox, receiver)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        results = [f.result(timeout=30) for f in futures]
    assert results[0][0].pk == results[1][0].pk
    assert sorted(created for _, created in results) == [False, True]
    assert ReceivedDocument.objects.count() == ValidationAttempt.objects.count() == 1


@pytest.mark.kosit
@pytest.mark.parametrize("rejected", [False, True])
def test_real_validation_retains_report(inbox, receiver, rejected):
    data = Path("tests/fixtures/valid_invoice.xml").read_bytes()
    if rejected:
        data = data.replace(
            b'<cbc:PayableAmount currencyID="EUR">119.00',
            b'<cbc:PayableAmount currencyID="EUR">999.00',
        )
    doc, _ = receive(inbox, receiver, data)
    attempt = doc.latest_attempt
    assert attempt.validation_state == ("rejected" if rejected else "accepted"), (
        attempt.findings
    )
    assert attempt.report and attempt.report_sha256
    assert attempt.evidence["manifest_sha256"]


@pytest.mark.parametrize(
    "supplied", [{"unknown": 1}, {"seconds": 0}, {"xml_depth": True}, []]
)
def test_invalid_limits_do_not_admit(inbox, receiver, settings, supplied):
    from django.core.exceptions import ImproperlyConfigured

    settings.DJANGO_XRECHNUNG = {"INBOUND_LIMITS": supplied}
    with pytest.raises(ImproperlyConfigured):
        receive(inbox, receiver)
    assert not ReceivedDocument.objects.exists()


@pytest.mark.parametrize(
    "kwargs", [{"filename": "\x00"}, {"filename": "x" * 256}, {"media_type": "x" * 101}]
)
def test_invalid_admission_metadata(inbox, receiver, kwargs):
    with pytest.raises(ValidationError):
        receive(inbox, receiver, **kwargs)
    assert not ReceivedDocument.objects.exists()


def test_binary_stream_required(inbox, receiver):
    with pytest.raises(TypeError):
        receive(inbox, receiver, io.StringIO("<a/>"))
    with pytest.raises(TypeError):
        receive(inbox, receiver, object())


def test_retry_applies_new_limits_without_changing_old_evidence(
    inbox, receiver, settings
):
    doc, _ = receive(inbox, receiver)
    old = doc.latest_attempt
    settings.DJANGO_XRECHNUNG = {"INBOUND_LIMITS": {"input_bytes": 1}}
    newer = retry_document(doc.pk, user=receiver)
    assert newer.validation_state == "unavailable"
    assert newer.evidence["limits"]["input_bytes"] == 1
    old.refresh_from_db()
    assert old.evidence["limits"]["input_bytes"] > 1
    assert read_artifact(doc.original) == b"<other/>"


def test_forged_primary_key_cannot_overwrite(inbox, receiver):
    from django.db import IntegrityError

    doc, _ = receive(inbox, receiver)
    with pytest.raises(IntegrityError), transaction.atomic():
        ReceivedDocument(
            id=doc.pk, inbox=inbox,
            original=ContentFile(b"replacement", name="r.bin"),
        ).save()
    doc.refresh_from_db()
    assert read_artifact(doc.original) == b"<other/>"


@pytest.mark.parametrize(
    "mode",
    ["missing", "bad_report", "big_report", "noisy", "slow", "accepted_bad_exit"],
)
def test_validator_failures_bounded_and_retained(
    inbox, receiver, settings, monkeypatch, tmp_path, mode
):
    from tests.test_validation import ACCEPTED

    home = fake_kosit_home(tmp_path / "validator")
    monkeypatch.setattr(
        "django_xrechnung.inbound_processing.validator_home", lambda **kw: home
    )
    executable = tmp_path / "java-stub"
    scripts = {
        "missing": "pass",
        "bad_report": "report.write_bytes(b'bad XML')",
        "big_report": "report.write_bytes(b'x'*(2*1024*1024))",
        "noisy": "print('x'*100000)",
        "slow": "time.sleep(10)",
        "accepted_bad_exit": f"report.write_bytes({ACCEPTED!r}); sys.exit(1)",
    }
    executable.write_text(
        f'#!{sys.executable}\nimport sys,time\nfrom pathlib import Path\nreport=Path(sys.argv[-1]).with_name("invoice-report.xml")\n'
        + f"Path({str(tmp_path / 'validator-started')!r}).touch()\n"
        + scripts[mode]
        + "\n"
    )
    executable.chmod(0o755)
    settings.DJANGO_XRECHNUNG = {
        "JAVA_BIN": str(executable),
        # Allow coverage to save its data before exec; the oversized report still
        # exceeds the worker's real file-size limit.
        "INBOUND_LIMITS": {
            "seconds": 5,
            "output_bytes": 1024,
            "report_bytes": 1024 * 1024,
        },
    }
    doc, _ = receive(
        inbox, receiver, Path("tests/fixtures/valid_invoice.xml").read_bytes()
    )
    assert doc.latest_attempt.validation_state == "unavailable"
    assert (tmp_path / "validator-started").exists()
    assert len(read_artifact(doc.latest_attempt.report)) <= 1024 * 1024
    assert ReceivedDocument.objects.get(pk=doc.pk).original


def test_processing_crash_is_retained(inbox, receiver, monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.inbound_processing.run_bounded", lambda *a, **k: (1, b"", b"")
    )
    doc, _ = receive(inbox, receiver)
    assert doc.latest_attempt.processing_state == "failed"
    assert doc.latest_attempt.validation_state == "unavailable"


def test_unavailable_processor_executable():
    with pytest.raises(ProcessingFailure, match="executable"):
        run_bounded(["/not/a/real/executable"], seconds=1, output_bytes=100)


def test_cross_inbox_access_can_be_granted_without_a_superuser(
    inbox, receiver, django_user_model
):
    """A shared mailbox needs a worker, not an administrator."""
    doc, _ = receive(inbox, receiver)
    colleague = django_user_model.objects.create_user(username="colleague")
    colleague.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="django_xrechnung",
            codename__in=[
                "view_inbox",
                "view_receiveddocument",
                "view_validationattempt",
            ],
        )
    )
    colleague = django_user_model.objects.get(pk=colleague.pk)
    assert not ReceivedDocument.objects.visible_to(colleague).exists()

    colleague.user_permissions.add(
        Permission.objects.get(codename="manage_all_inboxes")
    )
    colleague = django_user_model.objects.get(pk=colleague.pk)
    assert list(Inbox.objects.visible_to(colleague)) == [inbox]
    assert list(ReceivedDocument.objects.visible_to(colleague)) == [doc]
    assert ValidationAttempt.objects.visible_to(colleague).count() == 1
    # Still gated on the ordinary view permissions.
    colleague.user_permissions.remove(Permission.objects.get(codename="view_inbox"))
    colleague = django_user_model.objects.get(pk=colleague.pk)
    assert not ReceivedDocument.objects.visible_to(colleague).exists()
