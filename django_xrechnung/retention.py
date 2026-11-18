"""Retiring stored documents once the retention period has run out.

Nothing in normal operation removes an issued invoice or a received original: the
models refuse it, deliberately. Retention is the one case where they have to go,
and it is an explicit, scheduled act rather than something a stray ``delete()``
can do by accident. That is what this module is for, and it is the only supported
way to remove them.

Two steps, because they answer different questions:

``retire``        deletes the files and clears the paths, keeping the row and its
                  hashes. The invoice still exists as a record that it was issued;
                  the document itself is gone, and downloads answer ``410 Gone``.
``delete_record`` removes the row as well, for when even the record must not
                  remain. It bypasses the immutability guards, so call it knowing
                  that is what you want.

Neither decides *when*. The retention period that applies to you, and when it
starts, is a question for your accountant; see :doc:`../how-to/retention`.
"""

from django.db import models, router, transaction

# Every field that holds a file, by model name so this module does not import the
# models at load time.
ARTIFACT_FIELDS = {
    "XRechnungInvoice": (
        "xml",
        "pdf",
        "validation_report",
        "hybrid_report",
        "signature",
    ),
    "ReceivedDocument": ("original",),
    "ValidationAttempt": ("report", "extracted_xml"),
}


def artifact_fields(instance):
    try:
        return ARTIFACT_FIELDS[type(instance).__name__]
    except KeyError:
        raise TypeError(
            f"{type(instance).__name__} holds no retained documents."
        ) from None


def retire(instance, *, using=None):
    """Delete this row's stored files and forget where they were.

    Returns the number of files removed. The row, its hashes and its evidence stay:
    they are the record that the document existed and what it contained, which is
    usually the part that must outlive the document itself.

    Clearing the paths in the same transaction is what makes the row honest
    afterwards. A row still pointing at a deleted file is the worst of both: the
    application cannot tell a retired document from a lost one.
    """
    fields = artifact_fields(instance)
    using = using or instance._state.db or router.db_for_write(type(instance))
    removed = 0
    with transaction.atomic(using=using):
        for name in fields:
            stored = getattr(instance, name)
            if not stored:
                continue
            stored.delete(save=False)
            removed += 1
        # QuerySet.update() on the base class: the managers refuse bulk writes to
        # protect issued documents, and this is the one operation that must reach
        # past that guard.
        models.QuerySet.update(
            type(instance).objects.using(using).filter(pk=instance.pk),
            **dict.fromkeys(fields, ""),
        )
        for name in fields:
            getattr(instance, name).name = ""
    return removed


def delete_record(instance, *, using=None):
    """Remove the row and its files, past the guards that normally forbid it.

    Rows that other rows still point at are not removed: an invoice a credit note
    corrects, or a receipt with attempts, would leave the adjustment or the
    evidence referring to nothing. Retire or delete those first.
    """
    from .inbound_models import ValidationAttempt

    using = using or instance._state.db or router.db_for_write(type(instance))
    with transaction.atomic(using=using):
        if type(instance).__name__ == "ReceivedDocument":
            for attempt in ValidationAttempt.objects.using(using).filter(
                document=instance
            ):
                delete_record(attempt, using=using)
        retire(instance, using=using)
        return models.QuerySet.delete(
            type(instance).objects.using(using).filter(pk=instance.pk)
        )
