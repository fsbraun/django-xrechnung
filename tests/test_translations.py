"""The German catalogue is complete, unambiguous, and compiled.

Every user-visible string in this package is marked for translation, so a gap in
the catalogue is not a cosmetic problem: the message a German user has to act on
silently appears in English. A fuzzy entry is worse, because it shows a
translation that gettext itself is unsure belongs to the string.

Checking that the catalogue still *covers* today's source needs xgettext and runs
in CI; everything here needs nothing but the files that ship in the wheel.
"""

import gettext
import re
from pathlib import Path

import pytest

CATALOGUE = Path("django_xrechnung/locale/de/LC_MESSAGES")
PO = CATALOGUE / "django.po"
MO = CATALOGUE / "django.mo"


def entries():
    """(flags, context, msgid, msgstr) for every entry except the header.

    ``context`` is the msgctxt, or None. It has to be captured: gettext stores a
    contextual entry under "context\x04msgid", so a lookup that ignores the context
    silently misses it and the entry looks untranslated.
    """
    found = []
    for block in PO.read_text(encoding="utf-8").split("\n\n"):
        match = re.search(
            r'^msgid ((?:"[^"]*"\s*)+)^msgstr ((?:"[^"]*"\s*)+)', block, re.M
        )
        if not match:
            continue
        msgid = "".join(re.findall(r'"([^"]*)"', match.group(1)))
        msgstr = "".join(re.findall(r'"([^"]*)"', match.group(2)))
        context_match = re.search(r'^msgctxt ((?:"[^"]*"\s*)+)', block, re.M)
        context = (
            "".join(re.findall(r'"([^"]*)"', context_match.group(1)))
            if context_match
            else None
        )
        flags = re.findall(r"^#, (.+)$", block, re.M)
        if msgid:
            found.append((",".join(flags), context, msgid, msgstr))
    return found


def lookup_key(context, msgid):
    """How gettext keys an entry, with or without a context."""
    return f"{context}\x04{msgid}" if context else msgid


def test_the_catalogue_ships_and_is_not_empty():
    assert PO.is_file() and MO.is_file()
    assert len(entries()) > 100


def test_every_string_is_translated():
    untranslated = [msgid for _flags, _ctx, msgid, msgstr in entries() if not msgstr]
    assert untranslated == [], f"{len(untranslated)} untranslated: {untranslated[:5]}"


def test_no_entry_is_fuzzy():
    """A fuzzy entry is gettext guessing; it shows the wrong German to a user."""
    fuzzy = [msgid for flags, _ctx, msgid, _ in entries() if "fuzzy" in flags]
    assert fuzzy == [], f"resolve and unmark: {fuzzy}"


def test_format_placeholders_survive_translation():
    """A translation that drops or renames a placeholder raises at render time."""
    named = re.compile(r"%\(([^)]+)\)[sd]")
    for _flags, _ctx, msgid, msgstr in entries():
        assert set(named.findall(msgid)) == set(named.findall(msgstr)), msgid


def test_no_message_carries_a_stray_percent():
    """A literal % turns the message into a format string gettext will try to fill.

    This is not hypothetical: "7% or 19%" once had to be reworded for exactly this
    reason. Every % must belong to a named placeholder or be escaped as %%.
    """
    named = re.compile(r"%\(([^)]+)\)[sd]")
    for _flags, _ctx, msgid, msgstr in entries():
        for text in (msgid, msgstr):
            remaining = named.sub("", text).replace("%%", "")
            assert "%" not in remaining, text


def test_the_compiled_catalogue_matches_the_source():
    """A stale .mo is what actually reaches users: the .po is never read at runtime."""
    with MO.open("rb") as handle:
        compiled = gettext.GNUTranslations(handle)
    missing = [
        lookup_key(context, msgid)
        for _flags, context, msgid, msgstr in entries()
        if msgstr and compiled.gettext(lookup_key(context, msgid)) != msgstr
    ]
    assert missing == [], (
        f"{len(missing)} entries differ from the compiled catalogue; run "
        f"compilemessages and commit django.mo. First: {missing[:3]}"
    )


@pytest.mark.parametrize(
    ("english", "german"),
    [
        ("Finalized invoices cannot be edited.", "Abgeschlossene"),
        ("Can access inboxes and receipts belonging to any owner", "Posteingänge"),
        ("XML", "XML"),
    ],
)
def test_representative_strings_translate(english, german):
    with MO.open("rb") as handle:
        compiled = gettext.GNUTranslations(handle)
    assert german in compiled.gettext(english)
