"""Artifacts live in storage, and optionally in the django-filer library."""

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile

from django_xrechnung.artifacts import read_artifact
from django_xrechnung.artifacts import settings as artifact_settings
from django_xrechnung.models import XRechnungInvoice


def test_defaults_to_plain_django_storage(settings):
    settings.DJANGO_XRECHNUNG = {}
    assert artifact_settings() == {
        "BACKEND": "django",
        "STORAGE": "",
        "PATTERN": "xrechnung/{kind}/{year}/{name}",
        "FOLDER": "",
    }


@pytest.mark.parametrize(
    ("supplied", "message"),
    [
        ({"BACKEND": "s3"}, "must be one of"),
        ({"BACKEND": "filer"}, "FOLDER"),  # filer only with an explicit folder
        ({"BACKEND": "django", "FOLDER": "x"}, "applies to the filer backend"),
        ({"NONSENSE": 1}, "Unsupported ARTIFACTS keys"),
        ({"STORAGE": "no-such-storage"}, "names no configured storage"),
    ],
)
def test_configuration_is_checked(settings, supplied, message):
    settings.DJANGO_XRECHNUNG = {"ARTIFACTS": supplied}
    with pytest.raises(ImproperlyConfigured, match=message):
        from django_xrechnung.artifacts import resolve_storage

        artifact_settings()
        resolve_storage()


def test_pattern_places_files_where_configured(invoice, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    settings.DJANGO_XRECHNUNG = {
        "ARTIFACTS": {"PATTERN": "invoices/{year}/{number}/{kind}.xml"}
    }
    invoice.xml.save("ignored.xml", ContentFile(b"<Invoice/>"), save=False)
    assert invoice.xml.name.startswith("invoices/2026/INV-")
    assert invoice.xml.name.endswith("/invoice.xml")
    assert read_artifact(invoice.xml) == b"<Invoice/>"


def test_unknown_placeholder_is_reported(invoice, settings):
    settings.DJANGO_XRECHNUNG = {"ARTIFACTS": {"PATTERN": "{nope}/x.xml"}}
    with pytest.raises(ImproperlyConfigured, match="Unsupported placeholder"):
        invoice.xml.save("x.xml", ContentFile(b"x"), save=False)


def test_nothing_is_stored_in_the_database():
    """The point of the change: tables hold hashes and paths, never documents."""
    from django_xrechnung.inbound_models import ReceivedDocument, ValidationAttempt

    for model in (XRechnungInvoice, ReceivedDocument, ValidationAttempt):
        blobs = [
            f.name
            for f in model._meta.fields
            if f.get_internal_type() in {"BinaryField", "TextField"}
        ]
        assert blobs == [], (model.__name__, blobs)


def test_compatibility_readers_still_return_text_and_bytes(invoice):
    invoice.xml.save("x.xml", ContentFile(b"<Invoice/>"), save=False)
    invoice.pdf.save("x.pdf", ContentFile(b"%PDF-1.7"), save=False)
    assert invoice.xml_content == "<Invoice/>"
    assert invoice.pdf_content == b"%PDF-1.7"
    # Readable more than once: a FieldFile would be exhausted after the first read.
    assert invoice.xml_content == "<Invoice/>"
    assert invoice.pdf_content == b"%PDF-1.7"


def test_a_non_mapping_configuration_is_rejected(settings):
    settings.DJANGO_XRECHNUNG = {"ARTIFACTS": ["xrechnung"]}
    with pytest.raises(ImproperlyConfigured, match="must be a mapping"):
        artifact_settings()


def test_a_named_storage_is_the_one_used(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "archive": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "archive")},
        },
    }
    settings.DJANGO_XRECHNUNG = {"ARTIFACTS": {"STORAGE": "archive"}}
    from django_xrechnung.artifacts import resolve_storage

    assert resolve_storage().location == str(tmp_path / "archive")


def test_missing_filer_names_the_extra_to_install(settings, monkeypatch):
    """A project that opts into filer without installing it must be told which."""
    import builtins

    settings.DJANGO_XRECHNUNG = {
        "ARTIFACTS": {"BACKEND": "filer", "FOLDER": "XRechnung"}
    }
    real_import = builtins.__import__

    def refuse(name, *args, **kwargs):
        if name == "filer.settings":
            raise ImportError("No module named 'filer'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", refuse)
    from django_xrechnung.artifacts import resolve_storage

    with pytest.raises(ImproperlyConfigured, match=r"django-xrechnung\[filer\]"):
        resolve_storage()


def test_library_registration_is_skipped_without_the_filer_backend(invoice):
    """The default backend writes the file and stops: no library, no filer import."""
    from django_xrechnung.artifacts import file_in_library

    invoice.xml.save("x.xml", ContentFile(b"<Invoice/>"), save=False)
    assert file_in_library(invoice.xml, kind="invoice", instance=invoice) is None


def test_storing_none_clears_the_recorded_file(invoice):
    from django_xrechnung.artifacts import store_artifacts

    invoice.xml.save("x.xml", ContentFile(b"<Invoice/>"), save=False)
    store_artifacts(invoice, xml=None)
    assert invoice.xml.name == ""
    assert read_artifact(invoice.xml) == b""


# The filer backend is optional and opt-in. Skipping is per test, not per module:
# everything above must still run in an environment without django-filer.
requires_filer = pytest.mark.skipif(
    "filer" not in __import__("django.conf", fromlist=["settings"]).settings.INSTALLED_APPS,
    reason="install django-xrechnung[filer] to exercise the filer backend",
)


@requires_filer
def test_filer_backend_writes_to_the_filer_storage(settings):
    from django_xrechnung.artifacts import resolve_storage

    settings.DJANGO_XRECHNUNG = {
        "ARTIFACTS": {"BACKEND": "filer", "FOLDER": "XRechnung"}
    }
    from filer.settings import FILER_STORAGES

    engine = FILER_STORAGES["private"]["main"]["ENGINE"]
    resolved = resolve_storage()
    # Configured either as an instance or by dotted path; both must resolve.
    assert resolved is engine or type(resolved).__name__ == engine.rsplit(".", 1)[-1]


@requires_filer
@pytest.mark.django_db
def test_empty_folder_segments_do_not_create_unnamed_folders(invoice, settings, tmp_path):
    from filer.models import Folder

    settings.MEDIA_ROOT = str(tmp_path)
    settings.DJANGO_XRECHNUNG = {
        "ARTIFACTS": {"BACKEND": "filer", "FOLDER": "/XRechnung//{year}/"}
    }
    from django_xrechnung.artifacts import file_in_library

    invoice.xml.save("x.xml", ContentFile(b"<Invoice/>"), save=False)
    entry = file_in_library(invoice.xml, kind="invoice", instance=invoice)
    assert entry.folder.name == "2026"
    assert entry.folder.parent.name == "XRechnung"
    assert entry.folder.parent.parent is None
    assert not Folder.objects.filter(name="").exists()


@requires_filer
@pytest.mark.django_db
def test_filer_files_land_in_the_configured_folder(invoice, settings, tmp_path):
    from filer.models import File, Folder

    settings.MEDIA_ROOT = str(tmp_path)
    settings.DJANGO_XRECHNUNG = {
        "ARTIFACTS": {"BACKEND": "filer", "FOLDER": "XRechnung/{kind}/{year}"}
    }
    from django_xrechnung.artifacts import file_in_library

    invoice.xml.save("x.xml", ContentFile(b"<Invoice/>"), save=False)
    entry = file_in_library(invoice.xml, kind="invoice", instance=invoice)

    assert entry is not None
    assert read_artifact(invoice.xml) == b"<Invoice/>"
    # Through the library entry too: the row and the bytes have to agree about
    # which storage they are in, which is what a filer user actually reads.
    from django_xrechnung.artifacts import filer_storage

    assert filer_storage().exists(invoice.xml.name)
    assert entry.file.read() == b"<Invoice/>"
    # And not flat at the root of the private storage.
    assert "/" in invoice.xml.name
    # Filed where the configuration says, so it can be found in the media library.
    assert entry.folder.name == "2026"
    assert entry.folder.parent.name == "invoice"
    assert entry.folder.parent.parent.name == "XRechnung"
    assert Folder.objects.filter(name="XRechnung").count() == 1
    assert File.objects.filter(pk=entry.pk).exists()
    # Re-filing the same stored file does not create a duplicate library entry.
    again = file_in_library(invoice.xml, kind="invoice", instance=invoice)
    assert again.pk == entry.pk


def test_the_configured_storage_is_followed_when_it_changes(invoice, settings, tmp_path):
    """Django resolves a FileField's storage once, at import; the fields must not.

    Otherwise the storage a project configures is whichever one happened to be
    current when django_xrechnung was imported, and no test could ever see the
    difference.
    """
    from django_xrechnung.artifacts import resolve_storage

    settings.STORAGES = {
        **settings.STORAGES,
        "elsewhere": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "elsewhere")},
        },
    }
    settings.DJANGO_XRECHNUNG = {"ARTIFACTS": {"STORAGE": "elsewhere"}}
    invoice.xml.save("x.xml", ContentFile(b"<Invoice/>"), save=False)

    assert (tmp_path / "elsewhere" / invoice.xml.name).read_bytes() == b"<Invoice/>"
    assert resolve_storage().exists(invoice.xml.name)
    assert read_artifact(invoice.xml) == b"<Invoice/>"


def test_a_broken_configuration_is_a_check_error_not_an_import_crash(settings):
    """The fields must not resolve their storage before manage.py check can run."""
    from django.core.files.storage import Storage

    from django_xrechnung.artifacts import artifact_storage
    from django_xrechnung.checks import check_configuration

    settings.DJANGO_XRECHNUNG = {"ARTIFACTS": {"BACKEND": "s3"}}
    # Handing the field its storage still works; only using it fails.
    assert isinstance(artifact_storage(), Storage)
    reported = check_configuration(None)
    assert [message.id for message in reported] == ["django_xrechnung.E008"]
    assert "must be one of" in reported[0].msg


@pytest.mark.parametrize(
    ("supplied", "fragment"),
    [
        ({"BACKEND": "s3"}, "must be one of"),
        ({"BACKEND": "filer"}, "FOLDER"),
        ({"PATTERN": "{nope}/x.xml"}, "Unsupported placeholder"),
        ({"FOLDER": "x"}, "applies to the filer backend"),
        ({"STORAGE": "no-such-storage"}, "names no configured storage"),
        ({"TYPO": 1}, "Unsupported ARTIFACTS keys"),
        (["not-a-mapping"], "must be a mapping"),
    ],
)
def test_manage_py_check_reports_every_artifacts_mistake(settings, supplied, fragment):
    """Not at finalization, after the validator has run and the PDF is rendered."""
    from django_xrechnung.checks import check_configuration

    settings.DJANGO_XRECHNUNG = {"ARTIFACTS": supplied}
    reported = check_configuration(None)
    assert [message.id for message in reported] == ["django_xrechnung.E008"]
    assert fragment in reported[0].msg


def test_a_library_failure_never_costs_the_document(invoice, settings, monkeypatch):
    """Cataloguing is bookkeeping; it must not be able to lose an artifact."""
    from django_xrechnung import artifacts

    settings.DJANGO_XRECHNUNG = {
        "ARTIFACTS": {"BACKEND": "filer", "FOLDER": "XRechnung"}
    }

    def broken(*args, **kwargs):
        raise RuntimeError("media library is down")

    monkeypatch.setattr(artifacts, "_catalogue", broken)
    invoice.xml.save("x.xml", ContentFile(b"<Invoice/>"), save=False)
    assert artifacts.file_in_library(invoice.xml, kind="invoice", instance=invoice) is None
    assert read_artifact(invoice.xml) == b"<Invoice/>"
