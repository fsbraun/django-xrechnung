"""Failure exits of the pinned KoSIT installer.

The installer is what makes ``validator_home`` trustworthy: it is the only place a
downloaded jar and rules bundle are checked against the pinned digests. Every way
that check can fail has to leave nothing behind, or a later run would verify a
manifest that was written over an installation nobody vouched for.
"""

import io
import json
import zipfile

import pytest

from django_xrechnung import kosit


@pytest.fixture
def archives(tmp_path, monkeypatch):
    """A stand-in validator jar, rules zip and Peppol zip, with the pins moved to match.

    The Peppol zip is at ``tmp_path / "peppol.zip"``; every install passes it, so
    no test downloads anything.
    """
    jar = tmp_path / "validator.jar"
    jar.write_bytes(b"test validator")
    rules = tmp_path / "rules.zip"
    with zipfile.ZipFile(rules, "w") as bundle:
        bundle.writestr("scenarios.xml", b"<scenarios/>")
        bundle.writestr("resources/rule.xsl", b"<xsl/>")
    monkeypatch.setattr(kosit, "JAR_SHA256", kosit.digest(jar))
    monkeypatch.setattr(kosit, "RULES_SHA256", kosit.digest(rules))
    peppol = tmp_path / "peppol.zip"
    with zipfile.ZipFile(peppol, "w") as bundle:
        bundle.writestr("scenarios.xml", b"<scenarios peppol='yes'/>")
        bundle.writestr("resources/peppol.xslt", b"<xsl/>")
    monkeypatch.setattr(kosit, "PEPPOL_SHA256", kosit.digest(peppol))
    return jar, rules


@pytest.mark.parametrize("download", [False, True])
def test_verified_install_is_atomic(tmp_path, monkeypatch, archives, download):
    jar, rules = archives
    destination = tmp_path / "kosit"
    if download:
        payloads = {
            kosit.JAR_URL: jar.read_bytes(),
            kosit.RULES_URL: rules.read_bytes(),
            kosit.PEPPOL_URL: (tmp_path / "peppol.zip").read_bytes(),
        }
        monkeypatch.setattr(
            kosit.urllib.request,
            "urlopen",
            lambda url, **kw: io.BytesIO(payloads[url]),
        )
        result = kosit.install(destination)
    else:
        result = kosit.install(
            destination,
            validator_archive=jar,
            rules_archive=rules,
            peppol_archive=tmp_path / "peppol.zip",
        )

    assert result == destination
    assert (destination / kosit.JAR_NAME).read_bytes() == b"test validator"
    assert (destination / "scenarios.xml").read_bytes() == b"<scenarios/>"
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == kosit.VALIDATOR_LABEL
    assert manifest["peppol"] == kosit.PEPPOL_VERSION
    # The Peppol configuration gets a directory of its own, beside the XRechnung
    # scenarios.xml it would otherwise overwrite.
    assert (destination / "peppol/scenarios.xml").read_bytes() == (
        b"<scenarios peppol='yes'/>"
    )
    # Every extracted file is recorded, so validator_home can hash the lot.
    assert manifest["files"][kosit.JAR_NAME] == kosit.JAR_SHA256
    assert set(manifest["files"]) == {
        kosit.JAR_NAME,
        "scenarios.xml",
        "resources/rule.xsl",
        "peppol/scenarios.xml",
        "peppol/resources/peppol.xslt",
    }
    # The rules zip is not kept beside the extracted files.
    assert not (destination / "rules.zip").exists()


def test_existing_directory_is_never_overwritten(tmp_path, archives):
    jar, rules = archives
    destination = tmp_path / "kosit"
    destination.mkdir()
    (destination / "keep.txt").write_text("existing", encoding="utf-8")
    with pytest.raises(ValueError, match="will not be overwritten"):
        kosit.install(
            destination,
            validator_archive=jar,
            rules_archive=rules,
            peppol_archive=tmp_path / "peppol.zip",
        )
    assert (destination / "keep.txt").read_text(encoding="utf-8") == "existing"


@pytest.mark.parametrize("corrupt", ["validator", "rules", "peppol"])
def test_checksum_mismatch_leaves_no_destination(tmp_path, archives, corrupt):
    jar, rules = archives
    peppol = tmp_path / "peppol.zip"
    {"validator": jar, "rules": rules, "peppol": peppol}[corrupt].write_bytes(b"corrupt")
    destination = tmp_path / "kosit"
    with pytest.raises(ValueError, match="Checksum mismatch"):
        kosit.install(
            destination,
            validator_archive=jar,
            rules_archive=rules,
            peppol_archive=tmp_path / "peppol.zip",
        )
    assert not destination.exists()
    # Nothing is left over from the temporary working directory either.
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "peppol.zip",
        "rules.zip",
        "validator.jar",
    ]


def test_archive_escaping_the_installation_is_refused(tmp_path, monkeypatch, archives):
    jar, _ = archives
    rules = tmp_path / "rules.zip"
    with zipfile.ZipFile(rules, "w") as bundle:
        bundle.writestr("../escaped.xml", b"<scenarios/>")
    monkeypatch.setattr(kosit, "RULES_SHA256", kosit.digest(rules))
    destination = tmp_path / "kosit"
    with pytest.raises(ValueError, match="Unsafe archive path"):
        kosit.install(
            destination,
            validator_archive=jar,
            rules_archive=rules,
            peppol_archive=tmp_path / "peppol.zip",
        )
    assert not destination.exists()
    assert not (tmp_path / "escaped.xml").exists()


def test_download_failure_leaves_no_destination(tmp_path, monkeypatch, archives):
    def refuse(url, **kwargs):
        raise OSError("network is unreachable")

    monkeypatch.setattr(kosit.urllib.request, "urlopen", refuse)
    destination = tmp_path / "kosit"
    with pytest.raises(OSError, match="unreachable"):
        kosit.install(destination)
    assert not destination.exists()


def test_peppol_archive_escaping_its_directory_is_refused(tmp_path, monkeypatch, archives):
    jar, rules = archives
    peppol = tmp_path / "peppol.zip"
    with zipfile.ZipFile(peppol, "w") as bundle:
        # Inside the installation, but outside peppol/: it would replace the
        # XRechnung scenarios.
        bundle.writestr("../scenarios.xml", b"<scenarios/>")
    monkeypatch.setattr(kosit, "PEPPOL_SHA256", kosit.digest(peppol))
    destination = tmp_path / "kosit"
    with pytest.raises(ValueError, match="Unsafe archive path"):
        kosit.install(
            destination, validator_archive=jar, rules_archive=rules, peppol_archive=peppol
        )
    assert not destination.exists()
