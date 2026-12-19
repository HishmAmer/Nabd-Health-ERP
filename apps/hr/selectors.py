import datetime as dt

from django.db.models import Count
from django.utils import timezone

from .models import Department, Employee


def expiring_licenses(branch=None, days=60):
    today = timezone.localdate()
    return (
        Employee.objects.for_branch(branch)
        .filter(status="active", license_expiry__isnull=False, license_expiry__lte=today + dt.timedelta(days=days))
        .order_by("license_expiry")
    )


def hr_overview(branch=None):
    emps = Employee.objects.for_branch(branch)
    return {
        "headcount": emps.filter(status="active").count(),
        "by_kind": emps.filter(status="active").values("kind").annotate(n=Count("id")).order_by("-n"),
        "departments": Department.objects.for_branch(branch).annotate(n=Count("employees")).order_by("code"),
        "expiring": expiring_licenses(branch)[:10],
        "today": timezone.localdate(),
    }
