"""Install the pinned CLI jar: python -m django_xrechnung.verapdf DIRECTORY."""

import argparse
import hashlib
import json
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring

from .bounded import ProcessingFailure, run_bounded

VERAPDF_VERSION = "1.30.2"
VERAPDF_SHA256 = "889075253fb9df4db5482efb8f8208fb3b4f2e00f5f7e1b1e31edf6fb4b69bb6"

ARCHIVE_URL = (
    "https://software.verapdf.org/rel/1.30/verapdf-greenfield-1.30.2-installer.zip"
)
ARCHIVE_SHA256 = "6cc6341cb1af644044054b81f00a6590a7918abb18f762243de115258bcad838"
JAR_NAME = f"cli-{VERAPDF_VERSION}.jar"


def install(destination, *, java="java", archive=None):
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError(
            "Choose a new directory; existing installations are not overwritten."
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        work = Path(directory)
        bundle = work / "installer.zip"
        if archive:
            shutil.copyfile(archive, bundle)
        else:
            with (
                # ARCHIVE_URL is a pinned https constant
                urllib.request.urlopen(ARCHIVE_URL, timeout=60) as source,  # nosec B310
                bundle.open("wb") as target,
            ):
                size = 0
                while chunk := source.read(65536):
                    size += len(chunk)
                    if size > 40 * 1024 * 1024:
                        raise ValueError("Unexpected veraPDF archive size.")
                    target.write(chunk)
        if hashlib.sha256(bundle.read_bytes()).hexdigest() != ARCHIVE_SHA256:
            raise ValueError("veraPDF installer checksum mismatch.")
        installer = work / "installer.jar"
        with zipfile.ZipFile(bundle) as source:
            installer.write_bytes(
                source.read(
                    f"verapdf-greenfield-{VERAPDF_VERSION}/verapdf-izpack-installer-{VERAPDF_VERSION}.jar"
                )
            )
        root = Element("AutomatedInstallation", langpack="eng")
        SubElement(
            root, "com.izforge.izpack.panels.htmlhello.HTMLHelloPanel", id="welcome"
        )
        panel = SubElement(
            root, "com.izforge.izpack.panels.target.TargetPanel", id="install_dir"
        )
        SubElement(panel, "installpath").text = str(work / "installed")
        panel = SubElement(
            root, "com.izforge.izpack.panels.packs.PacksPanel", id="sdk_pack_select"
        )
        for index, name in enumerate(
            [
                "veraPDF GUI",
                "veraPDF Mac and *nix Scripts",
                "veraPDF Validation model",
                "veraPDF Documentation",
                "veraPDF Sample Plugins",
            ]
        ):
            SubElement(
                panel,
                "pack",
                index=str(index),
                name=name,
                selected="true" if index < 2 else "false",
            )
        SubElement(root, "com.izforge.izpack.panels.install.InstallPanel", id="install")
        SubElement(root, "com.izforge.izpack.panels.finish.FinishPanel", id="finish")
        instructions = work / "install.xml"
        instructions.write_bytes(tostring(root))
        code, _, _ = run_bounded(
            [
                str(java),
                "-Xmx512m",
                "-Duser.home=" + str(work),
                "-jar",
                str(installer),
                str(instructions),
            ],
            seconds=120,
            output_bytes=256 * 1024,
        )
        if code:
            raise ProcessingFailure("veraPDF installer did not complete.")
        cli = work / "installed" / "bin" / JAR_NAME
        if hashlib.sha256(cli.read_bytes()).hexdigest() != VERAPDF_SHA256:
            raise ValueError("veraPDF CLI checksum mismatch.")
        prepared = work / "ready"
        prepared.mkdir()
        shutil.copyfile(cli, prepared / JAR_NAME)
        (prepared / "manifest.json").write_text(
            json.dumps(
                {"version": VERAPDF_VERSION, "files": {JAR_NAME: VERAPDF_SHA256}},
                indent=2,
            )
        )
        prepared.rename(destination)
    return destination / JAR_NAME


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--java", default="java")
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    print(install(args.directory, java=args.java, archive=args.archive))
