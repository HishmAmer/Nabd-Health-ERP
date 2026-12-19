from django.core.management.base import BaseCommand

from apps.emr.services import load_icd10


class Command(BaseCommand):
    help = "Load ICD-10 codes (bundled common list, or a TSV of code<TAB>English<TAB>Arabic)."

    def add_arguments(self, parser):
        parser.add_argument("path", nargs="?")

    def handle(self, path=None, **options):
        self.stdout.write(self.style.SUCCESS(f"ICD-10 codes added: {load_icd10(path)}"))
