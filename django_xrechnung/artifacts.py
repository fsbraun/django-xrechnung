"""Where issued documents and received originals are kept.

Artifacts are files, not database columns: an invoice keeps its XML, PDF and reports,
and a receipt keeps the bytes it arrived as, for as long as the law requires. Holding
those in the database makes the tables grow without bound and gives no way to move
them onto cheaper storage. The database keeps the hashes, which are what the evidence
manifest attests.

Two backends:

``django``  the default. A ``FileField`` on a storage from Django's ``STORAGES``.
``filer``   opt-in, and only with an explicit folder: the same file, additionally
            registered in the django-filer media library so it can be found there.

Both are configured under ``DJANGO_XRECHNUNG["ARTIFACTS"]``; see the configuration
reference.
"""

import logging
from datetime import date

from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import Storage, default_storage, storages
from django.utils.text import get_valid_filename

logger = logging.getLogger(__name__)

BACKENDS = {"django", "filer"}
DEFAULT_PATTERN = "xrechnung/{kind}/{year}/{name}"


def settings():
    """The artifact configuration, validated."""
    from .config import config

    configured = config.get("ARTIFACTS") or {}
    if not isinstance(configured, dict):
        raise ImproperlyConfigured("ARTIFACTS must be a mapping.")
    unknown = configured.keys() - {"BACKEND", "STORAGE", "PATTERN", "FOLDER"}
    if unknown:
        raise ImproperlyConfigured(
            "Unsupported ARTIFACTS keys: " + ", ".join(sorted(unknown))
        )
    backend = configured.get("BACKEND", "django")
    if backend not in BACKENDS:
        raise ImproperlyConfigured(
            f"ARTIFACTS['BACKEND'] must be one of {sorted(BACKENDS)}, not {backend!r}."
        )
    if backend == "filer" and not configured.get("FOLDER"):
        # Without a folder the documents would land at the media library root, mixed
        # in with everything else, so it is required rather than guessed.
        raise ImproperlyConfigured(
            "ARTIFACTS['FOLDER'] is required with the filer backend: give the folder "
            "path documents are filed under, for example 'XRechnung/{kind}/{year}'."
        )
    if backend == "django" and configured.get("FOLDER"):
        raise ImproperlyConfigured(
            "ARTIFACTS['FOLDER'] applies to the filer backend; use 'PATTERN' to "
            "choose where the django backend writes."
        )
    return {
        "BACKEND": backend,
        "STORAGE": configured.get("STORAGE", ""),
        "PATTERN": configured.get("PATTERN", DEFAULT_PATTERN),
        "FOLDER": configured.get("FOLDER", ""),
    }


def resolve_storage():
    """The storage ``ARTIFACTS`` currently names."""
    options = settings()
    if options["BACKEND"] == "filer":
        return filer_storage()
    alias = options["STORAGE"]
    if not alias:
        return default_storage
    try:
        return storages[alias]
    except Exception as exc:  # InvalidStorageError, and anything a backend raises
        raise ImproperlyConfigured(
            f"ARTIFACTS['STORAGE'] names no configured storage: {alias!r}"
        ) from exc


class ConfiguredStorage(Storage):
    """The storage the fields hold: it forwards each operation to the configured one.

    Django resolves a ``FileField``'s storage once, when the field class is created.
    For an installed app that is import time, which is too early to be the only
    chance to read a setting: a misconfiguration would abort the import that
    ``manage.py check`` needs in order to report it, and an override in a test or a
    management command would never reach the field at all. Forwarding per operation
    keeps the fields honest about the configuration as it stands when a document is
    actually written or read.

    Resolution costs a settings snapshot, which is dictionary work next to the I/O
    it precedes.
    """

    def _target(self):
        return resolve_storage()

    def open(self, name, mode="rb"):
        return self._target().open(name, mode)

    def save(self, name, content, max_length=None):
        return self._target().save(name, content, max_length=max_length)

    def delete(self, name):
        return self._target().delete(name)

    def exists(self, name):
        return self._target().exists(name)

    def listdir(self, path):
        return self._target().listdir(path)

    def size(self, name):
        return self._target().size(name)

    def url(self, name):
        return self._target().url(name)

    def path(self, name):
        return self._target().path(name)

    def get_valid_name(self, name):
        return self._target().get_valid_name(name)

    def get_alternative_name(self, file_root, file_ext):
        return self._target().get_alternative_name(file_root, file_ext)

    def get_available_name(self, name, max_length=None):
        return self._target().get_available_name(name, max_length=max_length)

    def generate_filename(self, filename):
        return self._target().generate_filename(filename)

    def get_accessed_time(self, name):
        return self._target().get_accessed_time(name)

    def get_created_time(self, name):
        return self._target().get_created_time(name)

    def get_modified_time(self, name):
        return self._target().get_modified_time(name)


_STORAGE = ConfiguredStorage()


def artifact_storage():
    """The storage every artifact field uses.

    Passed to the fields as a callable so migrations record it by import path
    instead of freezing one project's storage choice into the migration history.
    """
    return _STORAGE


def filer_storage():
    """The storage django-filer writes its own files to."""
    try:
        from filer.settings import FILER_STORAGES
    except ImportError as exc:
        raise ImproperlyConfigured(
            "ARTIFACTS['BACKEND'] is 'filer' but django-filer is not installed. "
            "Install django-xrechnung[filer]."
        ) from exc
    storage = FILER_STORAGES["private"]["main"]["ENGINE"]
    if isinstance(storage, str):
        from django.utils.module_loading import import_string

        options = FILER_STORAGES["private"]["main"].get("OPTIONS", {})
        storage = import_string(storage)(**options)
    return storage


def render(pattern, *, kind, name, instance=None):
    """Fill a configured path pattern.

    ``{kind}`` is the artifact, ``{year}`` the invoice or receipt date, and ``{name}``
    the file name. Unknown placeholders are an error rather than a silent literal.
    """
    when = getattr(instance, "invoice_date", None) or getattr(
        instance, "received_at", None
    )
    values = {
        "kind": kind,
        "name": name,
        "year": (when or date.today()).strftime("%Y"),
        "month": (when or date.today()).strftime("%m"),
        # Sanitised only when present: get_valid_filename("") is an error, and a
        # receipt has no invoice number at all.
        "number": get_valid_filename(number) if (
            number := str(getattr(instance, "invoice_number", "") or "")
        ) else "",
        "pk": getattr(instance, "pk", "") or "",
    }
    try:
        return pattern.format(**values)
    except (KeyError, IndexError) as exc:
        raise ImproperlyConfigured(
            f"Unsupported placeholder in artifact path {pattern!r}: {exc}"
        ) from exc


def _artifact_path(instance, kind, extension):
    """Where the file goes inside the storage, for either backend.

    ``PATTERN`` applies to the filer backend too. Writing every document to the
    root of filer's private storage would put an unbounded number of files in one
    directory, and ``FOLDER`` only describes the library tree the user browses,
    not where the bytes land.
    """
    options = settings()
    name = f"{getattr(instance, 'pk', None) or 'new'}-{kind}.{extension}"
    return render(options["PATTERN"], kind=kind, name=name, instance=instance)


# One module-level function per artifact: migrations serialise upload_to by import
# path, so a closure or a factory would produce a reference that cannot be imported.
def invoice_xml_path(instance, filename):
    return _artifact_path(instance, "invoice", "xml")


def invoice_pdf_path(instance, filename):
    return _artifact_path(instance, "invoice", "pdf")


def validation_report_path(instance, filename):
    return _artifact_path(instance, "validation-report", "xml")


def hybrid_report_path(instance, filename):
    return _artifact_path(instance, "hybrid-report", "xml")


def invoice_signature_path(instance, filename):
    return _artifact_path(instance, "signature", "xml")


def receipt_original_path(instance, filename):
    return _artifact_path(instance, "receipt", "bin")


def attempt_report_path(instance, filename):
    return _artifact_path(instance, "attempt-report", "xml")


def attempt_extracted_path(instance, filename):
    return _artifact_path(instance, "attempt-extracted", "xml")


def file_in_library(field_file, *, kind, instance):
    """Register an already-stored file in the filer library, if that is configured.

    The file itself is written once, by the FileField; this only makes it visible in
    the media library under the configured folder.

    Never raises. Cataloguing a document is bookkeeping that can be redone; failing
    it must not stop a receipt being validated or roll back the attempt that proves
    the document was. A failure is logged, and the file is still in storage with the
    row pointing at it.
    """
    try:
        options = settings()
        if options["BACKEND"] != "filer" or not field_file:
            return None
        return _catalogue(field_file, options["FOLDER"], kind=kind, instance=instance)
    except Exception:  # noqa: BLE001  (any filer or storage failure, never fatal)
        logger.exception(
            "Could not file %s in the django-filer library; it is stored at %r.",
            kind,
            getattr(field_file, "name", ""),
        )
        return None


def _catalogue(field_file, folder_pattern, *, kind, instance):
    from filer.models import File, Folder

    parent = None
    for segment in (
        render(folder_pattern, kind=kind, name="", instance=instance)
        .strip("/")
        .split("/")
    ):
        if segment:
            parent, _ = Folder.objects.get_or_create(name=segment, parent=parent)
    existing = File.objects.filter(file=field_file.name).first()
    if existing:
        existing.folder = parent
        existing.save(update_fields=["folder"])
        return existing
    return File.objects.create(
        file=field_file.name,
        name=field_file.name.rsplit("/", 1)[-1],
        folder=parent,
        is_public=False,
    )


def store_artifacts(instance, **payloads):
    """Save each named artifact to storage and register it in the library if asked.

    ``instance`` is not saved: the caller writes the resulting names in the same
    statement that changes the row's status, so a half-stored invoice cannot be
    marked finalized.
    """
    from django.core.files.base import ContentFile

    for field, data in payloads.items():
        stored = getattr(instance, field)
        if data is None:
            stored.name = ""
            continue
        stored.save(f"{field}.bin", ContentFile(data), save=False)
        file_in_library(stored, kind=field, instance=instance)
    return instance


def read_artifact(field_file):
    """Read a stored artifact from the beginning, however often it is asked for.

    A FieldFile keeps its read position and may already have been consumed, so this
    reopens from storage rather than continuing where a previous reader stopped.
    """
    if not field_file:
        return b""
    with field_file.open("rb") as handle:
        return handle.read()


def attachment_path(instance, filename):
    # The extension is kept from the uploaded name so the stored file stays
    # recognisable; the MIME allowlist has already vetted it.
    import os

    extension = (os.path.splitext(filename)[1] or ".bin").lstrip(".").lower()
    return _artifact_path(instance, "attachment", extension)
