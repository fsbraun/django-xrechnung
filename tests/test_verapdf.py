"""Pinned installer failures must never leave an apparently usable installation."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from django_xrechnung import verapdf
from django_xrechnung.inbound_processing import ProcessingFailure


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    archive = tmp_path / "installer.zip"
    with zipfile.ZipFile(archive, "w") as target:
        target.writestr(
            f"verapdf-greenfield-{verapdf.VERAPDF_VERSION}/verapdf-izpack-installer-{verapdf.VERAPDF_VERSION}.jar",
            b"test installer",
        )
    monkeypatch.setattr(
        verapdf, "ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest()
    )
    monkeypatch.setattr(
        verapdf, "VERAPDF_SHA256", hashlib.sha256(b"test cli").hexdigest()
    )

    def run(command, **kwargs):
        work = Path(command[-1]).parent
        cli = work / "installed" / "bin" / verapdf.JAR_NAME
        cli.parent.mkdir(parents=True)
        cli.write_bytes(b"test cli")
        assert kwargs == {"seconds": 120, "output_bytes": 256 * 1024}
        return 0, b"", b""

    monkeypatch.setattr(verapdf, "run_bounded", run)
    return archive


@pytest.mark.parametrize("download", [False, True])
def test_verified_install_is_atomic(tmp_path, monkeypatch, bundle, download):
    destination = tmp_path / "checker"
    if download:
        monkeypatch.setattr(
            verapdf.urllib.request,
            "urlopen",
            lambda *a, **kw: io.BytesIO(bundle.read_bytes()),
        )
    result = verapdf.install(destination, archive=None if download else bundle)
    assert result.read_bytes() == b"test cli"
    assert (
        json.loads((destination / "manifest.json").read_text())["files"][result.name]
        == verapdf.VERAPDF_SHA256
    )
    with pytest.raises(ValueError, match="not overwritten"):
        verapdf.install(destination, archive=bundle)
    assert result.read_bytes() == b"test cli"


@pytest.mark.parametrize("failure", ["archive", "installer", "cli", "timeout"])
def test_install_failure_leaves_no_destination(tmp_path, monkeypatch, bundle, failure):
    if failure == "archive":
        bundle.write_bytes(b"corrupt")
    elif failure == "cli":
        monkeypatch.setattr(verapdf, "VERAPDF_SHA256", "incorrect")
    elif failure == "installer":
        monkeypatch.setattr(verapdf, "run_bounded", lambda *a, **kw: (1, b"", b""))
    else:

        def timeout(*args, **kwargs):
            raise ProcessingFailure("timeout")

        monkeypatch.setattr(verapdf, "run_bounded", timeout)
    destination = tmp_path / "checker"
    with pytest.raises((ValueError, ProcessingFailure)):
        verapdf.install(destination, archive=bundle)
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == [bundle]


def test_download_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(
        verapdf.urllib.request,
        "urlopen",
        lambda *a, **kw: io.BytesIO(b"x" * (40 * 1024 * 1024 + 1)),
    )
    with pytest.raises(ValueError, match="archive size"):
        verapdf.install(tmp_path / "checker")
    assert not list(tmp_path.iterdir())
