from django.core.files import File
from django.core.management.base import BaseCommand, CommandError

from apps.core.imports import run_import
from apps.core.models import Branch, ImportJob


class Command(BaseCommand):
    help = "Import patients, items or prices from an Excel file."

    def add_arguments(self, parser):
        parser.add_argument("kind", choices=["patients", "items", "prices"])
        parser.add_argument("path")
        parser.add_argument("--branch", help="branch code for imported patients")

    def handle(self, kind, path, branch=None, **options):
        branch_obj = Branch.objects.filter(code=branch).first() if branch else Branch.objects.first()
        if kind == "patients" and branch_obj is None:
            raise CommandError("Create a branch first.")
        with open(path, "rb") as fh:
            job = ImportJob.objects.create(kind=kind, file=File(fh, name=path.split("/")[-1]))
        run_import(job, branch_obj)
        self.stdout.write(f"created={job.created_count} updated={job.updated_count} errors={len(job.errors)}")
        for e in job.errors[:20]:
            self.stderr.write(e)
