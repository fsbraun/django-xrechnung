"""Verify that everything finalization needs is installed and working."""

import shutil
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from django_xrechnung.config import config


class Command(BaseCommand):
    # The configuration checks are reported below, so Django must not also print
    # them before this command's own output.
    requires_system_checks = []
    help = (
        "Check that the validator, PDF renderer and optional extras work, so "
        "problems surface here instead of when an invoice is finalized."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--skip-pdf",
            action="store_true",
            help="Do not import WeasyPrint, which takes a moment.",
        )

    def handle(self, *args, **options):
        self.failures = 0
        # Reported before anything else reads the settings: a rejected setting would
        # otherwise crash this command instead of being the thing it reports.
        self.stdout.write(self.style.MIGRATE_HEADING("Configuration"))
        self.check_settings()
        try:
            settings = config.snapshot()
        except ImproperlyConfigured as exc:
            self.stdout.write("")
            raise CommandError(
                "The settings above cannot be read, so nothing else can be checked."
            ) from exc
        self.stdout.write(self.style.MIGRATE_HEADING("Required for issuing invoices"))
        backend = self.check_validator(settings)
        from django_xrechnung.hybrid import pdfa_check

        try:
            pdfa = pdfa_check(settings)
        except ImproperlyConfigured:
            pdfa = None  # reported with the settings, as E010
        if backend == "python" and pdfa != "verapdf":
            self.report(None, "Java", "not needed by the Java-free backend")
        else:
            self.check_java(settings)
        if options["skip_pdf"]:
            self.report(None, "PDF rendering", "skipped")
        else:
            self.check_pdf()
        self.stdout.write(self.style.MIGRATE_HEADING("Optional"))
        self.check_daemon(settings, backend)
        self.check_extra("cii", ("drafthorse",))
        self.check_extra("inbound", ("drafthorse", "pypdf", "factur-x"))
        self.check_peppol(settings)
        self.check_hybrid(settings, pdfa)
        self.check_signing(settings)
        self.stdout.write("")
        if self.failures:
            raise CommandError(
                f"{self.failures} check(s) failed; see the hints above. "
                "Invoices cannot be issued until they pass."
            )
        self.stdout.write(self.style.SUCCESS("Everything needed is in place."))

    def check_settings(self):
        from django.core.checks import Error

        from django_xrechnung.checks import check_configuration, check_environment

        messages = check_configuration(None) + check_environment(None)
        for message in messages:
            # Warnings report as not-applicable, so a draft-only project, which is a
            # valid setup, does not count as a failure.
            self.report(
                False if isinstance(message, Error) else None,
                message.obj or "settings",
                message.msg,
                message.hint or "",
            )
        if not messages:
            self.report(True, "DJANGO_XRECHNUNG", "no configuration problems")

    def report(self, ok, label, detail, hint=""):
        """ok True/False/None for pass, fail and not-applicable."""
        mark, style = {
            True: ("OK  ", self.style.SUCCESS),
            False: ("FAIL", self.style.ERROR),
            None: ("--  ", self.style.WARNING),
        }[ok]
        self.stdout.write(f"  {style(mark)} {label:28} {detail}")
        if hint:
            self.stdout.write(f"       {hint}")
        if ok is False:
            self.failures += 1

    def check_java(self, settings):
        java = settings.get("JAVA_BIN", "java")
        path = shutil.which(java) or (java if Path(java).is_file() else None)
        if not path:
            return self.report(
                False, "Java", f"not found: {java}",
                "The KoSIT validator and veraPDF run on Java. Install a runtime, "
                "set DJANGO_XRECHNUNG['JAVA_BIN'] to its absolute path, or "
                "validate without Java: see VALIDATOR_BACKEND.",
            )
        try:
            # Java reports its version on stderr.
            result = subprocess.run(
                [path, "-version"], capture_output=True, timeout=60
            )
            first = (result.stderr or result.stdout).decode(
                "utf-8", errors="replace"
            ).splitlines()
            self.report(True, "Java", first[0] if first else path)
        except (OSError, subprocess.SubprocessError) as exc:
            self.report(False, "Java", f"{path} did not run: {exc}")

    def check_validator(self, settings):
        """Report the installation and its backend; return the backend, or None."""
        from django_xrechnung.kosit import RULES_VERSION, VALIDATOR_LABEL
        from django_xrechnung.kosit_runner import (
            ValidatorUnavailable,
            saxon_version,
            select_backend,
            validator_home,
        )

        if not settings.get("KOSIT_HOME"):
            return self.report(
                False, "KoSIT validator", "KOSIT_HOME is not configured",
                "Run: python -m django_xrechnung.kosit /absolute/path (add "
                "--rules-only to validate without Java), then set "
                "DJANGO_XRECHNUNG['KOSIT_HOME'].",
            )
        try:
            home = validator_home(configured=settings["KOSIT_HOME"])
        except ValidatorUnavailable as exc:
            return self.report(
                False, "KoSIT validator", str(exc),
                "Reinstall with python -m django_xrechnung.kosit into a new directory.",
            )
        try:
            backend = select_backend(settings, home)
        except ImproperlyConfigured:
            return None  # reported under Configuration as E009
        except ValidatorUnavailable as exc:
            return self.report(False, "Validator backend", str(exc))
        if backend == "python":
            self.report(
                True, "Validation rules", f"XRechnung {RULES_VERSION} at {home}"
            )
            self.check_saxon(saxon_version())
        else:
            self.report(True, "KoSIT validator", f"{VALIDATOR_LABEL} at {home}")
        self.check_scenarios(home)
        return backend

    def check_saxon(self, installed):
        """Load the library once, in a process of its own, as a validation does."""
        try:
            result = subprocess.run(
                [sys.executable, "-c", "import saxonche"],
                capture_output=True,
                timeout=60,
            )
            problem = result.stderr.decode("utf-8", errors="replace").strip()
            problem = problem.splitlines()[-1:] if result.returncode else None
        except (OSError, subprocess.SubprocessError) as exc:
            problem = [str(exc)]
        if problem is None:
            return self.report(
                True, "Validator backend", f"Java-free, SaxonC-HE {installed}"
            )
        self.report(
            False, "Validator backend", "SaxonC-HE does not load: " + "".join(problem),
            "Reinstall with: pip install --force-reinstall 'django-xrechnung[validator]'",
        )

    def check_scenarios(self, home):
        try:
            from django_xrechnung.inbound_profiles import scenario_repository

            scenarios = scenario_repository(home, "xrechnung")
            self.report(True, "Scenario repository", f"prepared at {scenarios.repository}")
        except Exception as exc:  # noqa: BLE001  (report anything, never crash here)
            self.report(False, "Scenario repository", str(exc))

    def check_peppol(self, settings):
        """Optional: an installation from before Peppol still issues XRechnung."""
        from django_xrechnung.inbound_profiles import has_peppol
        from django_xrechnung.kosit import PEPPOL_VERSION
        from django_xrechnung.kosit_runner import ValidatorUnavailable, validator_home

        try:
            home = validator_home(configured=settings.get("KOSIT_HOME", ""))
        except ValidatorUnavailable:
            return self.report(None, "Peppol rules", "no verified installation")
        if has_peppol(home):
            return self.report(True, "Peppol rules", f"Peppol BIS Billing {PEPPOL_VERSION}")
        self.report(
            None, "Peppol rules", "not in this installation; Peppol output unavailable",
            "Install a new one with python -m django_xrechnung.kosit and point "
            "KOSIT_HOME at it.",
        )

    def check_pdf(self):
        try:
            import weasyprint

            self.report(True, "PDF rendering", f"WeasyPrint {weasyprint.__version__}")
        except (ImportError, OSError) as exc:
            self.report(
                False, "PDF rendering", str(exc),
                "WeasyPrint needs Pango and a font. On Debian/Ubuntu: apt-get install "
                "libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core",
            )

    def check_daemon(self, settings, backend=None):
        url = settings.get("KOSIT_URL", "")
        if url and backend == "python":
            return self.report(
                None, "Validator daemon", "ignored by the Java-free backend"
            )
        if not url:
            return self.report(
                None, "Validator daemon", "not configured (a process per document)"
            )
        from django_xrechnung.kosit_runner import ValidatorUnavailable, daemon_version

        try:
            self.report(True, "Validator daemon", f"{url} runs {daemon_version(url, timeout=30)}")
        except ValidatorUnavailable as exc:
            self.report(False, "Validator daemon", str(exc))

    def check_extra(self, name, packages):
        missing = []
        for package in packages:
            try:
                version(package)
            except PackageNotFoundError:
                missing.append(package)
        if missing:
            self.report(
                None, f"[{name}] extra", "missing " + ", ".join(missing),
                f"Install with: pip install 'django-xrechnung[{name}]'",
            )
        else:
            self.report(True, f"[{name}] extra", "installed")

    def check_hybrid(self, settings, pdfa):
        if pdfa != "verapdf":
            return self.report(
                None,
                "veraPDF (Factur-X)",
                "not used; hybrid output is issued on the structural checks alone",
            )
        from django_xrechnung.hybrid import checker
        from django_xrechnung.kosit_runner import ValidatorUnavailable

        try:
            self.report(True, "veraPDF (Factur-X)", str(checker(settings)))
        except ValidatorUnavailable as exc:
            self.report(
                False, "veraPDF (Factur-X)", str(exc),
                "Run: python -m django_xrechnung.verapdf /absolute/path",
            )

    def check_signing(self, settings):
        from datetime import datetime, timedelta, timezone

        from django_xrechnung.signing import SignatureError, get_signer, sign_detached

        try:
            signer = get_signer(settings)
            if signer is None:
                return self.report(None, "Signing (XAdES)", "not configured")
            # A real signature over a throwaway document: proves the key signs, not
            # only that it loads, which matters most for an HSM or a remote signer.
            _, evidence = sign_detached(
                b"<probe/>", signer=signer, reference="probe.xml"
            )
        except (ImproperlyConfigured, SignatureError) as exc:
            return self.report(False, "Signing (XAdES)", str(exc))
        not_after = datetime.fromisoformat(evidence["certificate_not_after"])
        if not_after - datetime.now(timezone.utc) < timedelta(days=30):
            return self.report(
                None, "Signing (XAdES)",
                f"{evidence['certificate_subject']} expires {not_after:%Y-%m-%d}",
                "Renew the signing certificate; issuance stops once it has expired.",
            )
        self.report(
            True, "Signing (XAdES)",
            f"{evidence['certificate_subject']}, valid to {not_after:%Y-%m-%d}",
        )
