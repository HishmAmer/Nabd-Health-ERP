from django.core.management.base import BaseCommand

from apps.core.tasks import backup_database


class Command(BaseCommand):
    help = "Dump the database to BACKUP_DIR (same task Celery Beat runs nightly)."

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(f"Backup written: {backup_database()}"))
