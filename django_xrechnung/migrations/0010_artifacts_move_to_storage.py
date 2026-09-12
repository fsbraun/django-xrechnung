"""Move issued documents and received originals out of the database into storage.

The generated form of this change would have dropped the blob columns and added file
columns beside them, losing every stored document, and would have asked PostgreSQL to
reinterpret a bytea column as varchar. Instead the old columns are renamed aside, the
files are written to the configured storage, and only then are the columns dropped.

Reversing copies the files back into the columns, so a rollback keeps the documents.
It does not delete them from storage: nothing here removes a file that an invoice or
a receipt may still be the only record of.
"""

from django.core.files.base import ContentFile
from django.db import migrations, models

import django_xrechnung.artifacts

# (model, blob column renamed aside, new file field, extension)
ARTIFACTS = [
    ("xrechnunginvoice", "legacy_xml_content", "xml", "xml", True),
    ("xrechnunginvoice", "legacy_pdf_content", "pdf", "pdf", False),
    ("xrechnunginvoice", "legacy_validation_report", "validation_report", "xml", True),
    ("xrechnunginvoice", "legacy_hybrid_report", "hybrid_report", "xml", True),
    ("receiveddocument", "legacy_original", "original", "bin", False),
    ("validationattempt", "legacy_report", "report", "xml", False),
    ("validationattempt", "legacy_extracted_xml", "extracted_xml", "xml", False),
]


def flush_deferred_triggers(connection):
    """Let the rows just written settle before the columns beside them are dropped.

    PostgreSQL creates foreign keys as deferrable, so every row this migration
    writes leaves a pending trigger event, and it refuses to ALTER a table that has
    any. Setting the constraints immediate fires them inside this transaction, so
    the data move and the column drop stay one unit.
    """
    if connection.vendor == "postgresql":
        connection.check_constraints()


def to_storage(apps, schema_editor):
    database = schema_editor.connection.alias
    for model_name, legacy, target, extension, is_text in ARTIFACTS:
        model = apps.get_model("django_xrechnung", model_name)
        for row in model.objects.using(database).iterator(chunk_size=50):
            data = getattr(row, legacy)
            if not data:
                continue
            payload = data.encode("utf-8") if is_text else bytes(data)
            getattr(row, target).save(
                f"{row.pk}-{target}.{extension}", ContentFile(payload), save=False
            )
            row.save(using=database, update_fields=[target])
    flush_deferred_triggers(schema_editor.connection)


def from_storage(apps, schema_editor):
    database = schema_editor.connection.alias
    for model_name, legacy, target, _extension, is_text in ARTIFACTS:
        model = apps.get_model("django_xrechnung", model_name)
        for row in model.objects.using(database).iterator(chunk_size=50):
            stored = getattr(row, target)
            if not stored:
                continue
            with stored.open("rb") as handle:
                data = handle.read()
            setattr(row, legacy, data.decode("utf-8") if is_text else data)
            row.save(using=database, update_fields=[legacy])
    flush_deferred_triggers(schema_editor.connection)


def file_field(upload_to, verbose_name):
    return models.FileField(
        blank=True,
        editable=False,
        max_length=500,
        storage=django_xrechnung.artifacts.artifact_storage,
        upload_to=upload_to,
        verbose_name=verbose_name,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("django_xrechnung", "0009_xrechnunginvoice_output_formats_and_evidence"),
    ]

    operations = [
        # Keep the data reachable while the new columns are filled.
        migrations.RenameField("xrechnunginvoice", "xml_content", "legacy_xml_content"),
        migrations.RenameField("xrechnunginvoice", "pdf_content", "legacy_pdf_content"),
        migrations.RenameField(
            "xrechnunginvoice", "validation_report", "legacy_validation_report"
        ),
        migrations.RenameField(
            "xrechnunginvoice", "hybrid_report", "legacy_hybrid_report"
        ),
        migrations.RenameField("receiveddocument", "original", "legacy_original"),
        migrations.RenameField("validationattempt", "report", "legacy_report"),
        migrations.RenameField(
            "validationattempt", "extracted_xml", "legacy_extracted_xml"
        ),
        migrations.AddField(
            "xrechnunginvoice",
            "xml",
            file_field(django_xrechnung.artifacts.invoice_xml_path, "XML"),
        ),
        migrations.AddField(
            "xrechnunginvoice",
            "pdf",
            file_field(django_xrechnung.artifacts.invoice_pdf_path, "PDF"),
        ),
        migrations.AddField(
            "xrechnunginvoice",
            "validation_report",
            file_field(
                django_xrechnung.artifacts.validation_report_path, "Validation report"
            ),
        ),
        migrations.AddField(
            "xrechnunginvoice",
            "hybrid_report",
            file_field(django_xrechnung.artifacts.hybrid_report_path, "Hybrid report"),
        ),
        migrations.AddField(
            "receiveddocument",
            "original",
            file_field(
                django_xrechnung.artifacts.receipt_original_path, "Original document"
            ),
        ),
        migrations.AddField(
            "validationattempt",
            "report",
            file_field(
                django_xrechnung.artifacts.attempt_report_path, "Validation report"
            ),
        ),
        migrations.AddField(
            "validationattempt",
            "extracted_xml",
            file_field(
                django_xrechnung.artifacts.attempt_extracted_path, "Extracted XML"
            ),
        ),
        migrations.RunPython(to_storage, from_storage),
        migrations.RemoveField("xrechnunginvoice", "legacy_xml_content"),
        migrations.RemoveField("xrechnunginvoice", "legacy_pdf_content"),
        migrations.RemoveField("xrechnunginvoice", "legacy_validation_report"),
        migrations.RemoveField("xrechnunginvoice", "legacy_hybrid_report"),
        migrations.RemoveField("receiveddocument", "legacy_original"),
        migrations.RemoveField("validationattempt", "legacy_report"),
        migrations.RemoveField("validationattempt", "legacy_extracted_xml"),
    ]
