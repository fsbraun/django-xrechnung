"""Write a durable scenario repository and print how to serve it."""

import shutil
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from django_xrechnung.config import config
from django_xrechnung.inbound_profiles import (
    FACTURX_PROFILES,
    MERGED_CONFIG,
    XRECHNUNG_CONFIG,
    build_repository,
)
from django_xrechnung.kosit import JAR_NAME
from django_xrechnung.kosit_runner import (
    ValidatorUnavailable,
    has_validator,
    validator_home,
)


class Command(BaseCommand):
    help = (
        "Prepare a validator scenario repository in a directory that outlives this "
        "process, so one long-lived validator can be started from it."
    )

    def add_arguments(self, parser):
        parser.add_argument("directory", type=Path)
        parser.add_argument(
            "--replace",
            action="store_true",
            help="Overwrite the directory if it already exists.",
        )
        parser.add_argument(
            "--port", type=int, default=8081, help="Port for the printed command."
        )

    def handle(self, *args, **options):
        destination = options["directory"].resolve()
        if destination.exists():
            if not options["replace"]:
                raise CommandError(
                    f"{destination} already exists. Pass --replace to overwrite it."
                )
            shutil.rmtree(destination)
        settings = config.snapshot()
        try:
            home = validator_home(configured=settings.get("KOSIT_HOME", ""))
        except ValidatorUnavailable as exc:
            raise CommandError(str(exc)) from exc
        if not has_validator(home):
            raise CommandError(
                "KOSIT_HOME holds the rules without the KoSIT validator, so there is "
                "no validator to start. The Java-free backend prepares its scenarios "
                "itself and needs no directory."
            )

        configs = build_repository(home, destination)
        merged = destination / MERGED_CONFIG
        # With neither the Factur-X nor the Peppol rules only the XRechnung route
        # exists, so there is no all-routes configuration to serve.
        config_path = merged if "all" in configs else destination / XRECHNUNG_CONFIG
        self.stdout.write(
            self.style.SUCCESS(f"Prepared {len(configs)} route(s) in {destination}")
        )
        for route in sorted(configs):
            self.stdout.write(f"  {route}")
        if not set(FACTURX_PROFILES.values()) & set(configs):
            self.stdout.write(
                self.style.WARNING(
                    "  Install django-xrechnung[inbound] for the Factur-X routes."
                )
            )
        if "peppol" not in configs:
            self.stdout.write(
                self.style.WARNING(
                    "  This installation predates the Peppol rules; install a new "
                    "one with python -m django_xrechnung.kosit for the Peppol route."
                )
            )
        self.stdout.write("")
        self.stdout.write("Start one validator for every route:")
        self.stdout.write(
            f"  {settings.get('JAVA_BIN', 'java')} -Xmx512m -jar {home / JAR_NAME} \\\n"
            f"      -s {config_path} -r {destination} \\\n"
            f"      -D -H 127.0.0.1 -P {options['port']} --disable-gui"
        )
        self.stdout.write("")
        self.stdout.write("Then point the application at it:")
        self.stdout.write(
            f"  DJANGO_XRECHNUNG = {{..., "
            f'"KOSIT_URL": "http://127.0.0.1:{options["port"]}"}}'
        )
        self.stdout.write(
            "Bind it to the loopback interface only: it validates whatever is posted "
            "to it."
        )
