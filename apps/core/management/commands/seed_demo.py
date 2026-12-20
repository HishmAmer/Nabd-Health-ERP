from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import translation

from apps.core.demo.data import DEMO_PASSWORD
from apps.core.demo.seed import Seeder


class Command(BaseCommand):
    help = "Fill an empty database with six months of fictional demo data (two branches, staff, patients, visits)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=182)
        parser.add_argument("--patients", type=int, default=300)
        parser.add_argument("--seed", type=int, default=2026, help="Random seed, for a repeatable data set.")

    def handle(self, *args, days, patients, seed, **options):
        from apps.accounts.models import User
        from apps.patients.models import Patient

        if Patient.objects.exists() or User.objects.filter(username="admin").exists():
            raise CommandError("The database already has data. seed_demo only runs on a fresh, migrated database.")
        # Commands run with translations off; stored texts (charge lines, messages) follow the site language.
        with translation.override(settings.LANGUAGE_CODE):
            Seeder(days=days, patients=patients, seed=seed, log=self.stdout.write).run()
        self.stdout.write(self.style.SUCCESS(f"Demo ready. Every demo user's password is {DEMO_PASSWORD}"))
