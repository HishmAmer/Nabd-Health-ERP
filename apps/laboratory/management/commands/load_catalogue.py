from django.core.management.base import BaseCommand

from apps.laboratory.catalogue import load_catalogue


class Command(BaseCommand):
    help = "Load the starter lab tests, panels, imaging exams and report templates (safe to run again)."

    def handle(self, *args, **options):
        created = load_catalogue()
        self.stdout.write(self.style.SUCCESS(f"Catalogue ready ({created} new lab tests)."))
