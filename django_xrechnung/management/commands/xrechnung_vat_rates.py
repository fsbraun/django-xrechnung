"""Compare the app's VAT rate table with the European Commission's TEDB."""

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from django_xrechnung.countries import EU_MEMBER_STATES
from django_xrechnung.tedb import TedbUnavailable, check


class Command(BaseCommand):
    help = (
        "Ask the Commission's Taxes in Europe Database for the VAT rates of the EU "
        "member states and report where the app's table differs. Contacts "
        "ec.europa.eu; exits with status 1 when there are differences."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--date",
            type=date.fromisoformat,
            default=None,
            help="The date to compare, as YYYY-MM-DD. Defaults to today.",
        )
        parser.add_argument(
            "--country",
            action="append",
            dest="countries",
            metavar="CODE",
            help="Check only this member state; repeat for more. GR is Greece.",
        )
        parser.add_argument(
            "--timeout", type=int, default=60, help="Seconds to wait for TEDB."
        )

    def handle(self, *args, **options):
        on = options["date"] or date.today()
        countries = options["countries"] or sorted(EU_MEMBER_STATES)
        unknown = sorted(set(countries) - EU_MEMBER_STATES)
        if unknown:
            raise CommandError(
                f"TEDB covers EU member states only, not {', '.join(unknown)}."
            )
        try:
            differences = check(on, countries=countries, timeout=options["timeout"])
        except TedbUnavailable as exc:
            raise CommandError(str(exc)) from exc
        if not differences:
            self.stdout.write(
                self.style.SUCCESS(
                    f"The table matches TEDB for {len(countries)} member states "
                    f"on {on.isoformat()}."
                )
            )
            return
        for difference in differences:
            self.stdout.write(str(difference))
        raise CommandError(
            f"{len(differences)} difference(s) on {on.isoformat()}. Update "
            "VAT_RATES in django_xrechnung/countries.py, or record a deliberate "
            "difference in django_xrechnung/tedb.py."
        )
