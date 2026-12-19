from django.core.management.base import BaseCommand

from apps.accounts.services import sync_roles


class Command(BaseCommand):
    help = "Create/refresh the built-in roles and their permissions."

    def handle(self, *args, **options):
        sync_roles()
        self.stdout.write(self.style.SUCCESS("Roles synced."))
