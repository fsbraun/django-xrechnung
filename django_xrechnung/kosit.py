"""Install a pinned KoSIT distribution: python -m django_xrechnung.kosit DIRECTORY.

With ``--rules-only`` the validator jar is left out. The installation then holds the
pinned rules alone, which is all the Java-free backend needs.

Every installation also holds KoSIT's configuration for Peppol BIS Billing 3.0 in
``peppol/``, with OpenPeppol's rules. An installation made before it was added
still validates XRechnung and Factur-X; Peppol invoices need a new one.
"""

import argparse
import hashlib
import json
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

VALIDATOR_VERSION = "1.6.3"
RULES_VERSION = "3.0.2-2026-08-31"
VALIDATOR_LABEL = f"KoSIT {VALIDATOR_VERSION}; XRechnung {RULES_VERSION}"
JAR_NAME = f"validator-{VALIDATOR_VERSION}-standalone.jar"
JAR_SHA256 = "799e64befca97d4080e03608c80b85dd5a5ecc5f4ae4f35d1116ec2855b9a7c9"
RULES_SHA256 = "2530cd107c414511c5d0462ec10f886910395abfca820db82e83d70bf01221a8"
JAR_URL = f"https://github.com/itplr-kosit/validator/releases/download/v{VALIDATOR_VERSION}/{JAR_NAME}"
RULES_URL = "https://github.com/itplr-kosit/validator-configuration-xrechnung/releases/download/v2026-08-31/xrechnung-3.0.2-validator-configuration-2026-08-31.zip"
# The "May 2026" release of Peppol BIS Billing, in force since 17 August 2026.
PEPPOL_VERSION = "3.0.21"
PEPPOL_DIRECTORY = "peppol"
PEPPOL_SHA256 = "399395de5f6240a76ccc5751e4ee9dd329e37f5f7cfe4ee5c93188294ce8cd68"
PEPPOL_URL = f"https://github.com/itplr-kosit/validator-configuration-bis/releases/download/release-{PEPPOL_VERSION}/validation-configuration-bis-{PEPPOL_VERSION}.zip"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def install(
    destination,
    validator_archive=None,
    rules_archive=None,
    rules_only=False,
    peppol_archive=None,
):
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError(
            "Choose a new directory; an existing installation will not be overwritten."
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        work = Path(work)
        installation = work / "installation"
        installation.mkdir()
        archives = [
            (JAR_URL, JAR_SHA256, validator_archive, JAR_NAME, None),
            (RULES_URL, RULES_SHA256, rules_archive, "rules.zip", None),
            (PEPPOL_URL, PEPPOL_SHA256, peppol_archive, "peppol.zip", PEPPOL_DIRECTORY),
        ]
        for url, checksum, local, filename, subdirectory in (
            archives[1:] if rules_only else archives
        ):
            archive = work / filename
            if local:
                shutil.copyfile(local, archive)
            else:
                with (
                    # url is one of the three pinned https constants
                    urllib.request.urlopen(url, timeout=60) as response,  # nosec B310
                    archive.open("wb") as output,
                ):
                    shutil.copyfileobj(response, output)
            if digest(archive) != checksum:
                raise ValueError(f"Checksum mismatch for {filename}")
            if filename.endswith(".jar"):
                shutil.copyfile(archive, installation / filename)
            else:
                target_directory = installation / (subdirectory or "")
                target_directory.mkdir(exist_ok=True)
                with zipfile.ZipFile(archive) as bundle:
                    for member in bundle.infolist():
                        target = (target_directory / member.filename).resolve()
                        if target_directory.resolve() not in target.parents:
                            raise ValueError("Unsafe archive path")
                    bundle.extractall(target_directory)
        manifest = {
            "version": VALIDATOR_LABEL,
            "peppol": PEPPOL_VERSION,
            "files": {
                str(p.relative_to(installation)): digest(p)
                for p in sorted(installation.rglob("*"))
                if p.is_file()
            },
        }
        (installation / "manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        installation.rename(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--validator-archive", type=Path)
    parser.add_argument("--rules-archive", type=Path)
    parser.add_argument("--peppol-archive", type=Path)
    parser.add_argument(
        "--rules-only",
        action="store_true",
        help="Leave out the validator jar; for the Java-free backend.",
    )
    args = parser.parse_args()
    print(
        install(
            args.directory,
            args.validator_archive,
            args.rules_archive,
            rules_only=args.rules_only,
            peppol_archive=args.peppol_archive,
        )
    )
