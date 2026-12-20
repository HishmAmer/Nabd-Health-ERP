import datetime as dt

from django.conf import settings
from django.db.models import Count, Q, Sum
from django.utils import timezone

from .models import Attendance, Commission, Department, Employee, LeaveRequest, PayrollRun


def expiring_licenses(branch=None, days=None):
    days = settings.HR_LICENSE_ALERT_DAYS if days is None else days
    today = timezone.localdate()
    return (
        Employee.objects.for_branch(branch)
        .filter(status="active", license_expiry__isnull=False, license_expiry__lte=today + dt.timedelta(days=days))
        .order_by("license_expiry")
    )


def leave_requests(branch=None):
    qs = LeaveRequest.objects.select_related("employee", "leave_type")
    return qs.filter(employee__branch=branch) if branch is not None else qs


def attendance_today(branch=None, day=None):
    day = day or timezone.localdate()
    qs = Attendance.objects.filter(date=day)
    if branch is not None:
        qs = qs.filter(employee__branch=branch)
    counts = dict(qs.values_list("status").annotate(n=Count("id")))
    return {
        "present": counts.get("present", 0) + counts.get("late", 0),
        "late": counts.get("late", 0),
        "absent": counts.get("absent", 0),
        "leave": counts.get("leave", 0),
    }


def unsettled_commissions(branch=None):
    qs = Commission.objects.filter(payslip__isnull=True)
    if branch is not None:
        qs = qs.filter(doctor__branch=branch)
    return (
        qs.values("doctor", "doctor__name_ar")
        .annotate(total=Sum("amount"), lines=Count("id", filter=Q(is_reversal=False)))
        .order_by("-total")
    )


def hr_overview(branch=None):
    emps = Employee.objects.for_branch(branch)
    active = emps.filter(status="active")
    kinds = dict(Employee.KINDS)
    by_kind = [
        {"kind": kinds.get(r["kind"], r["kind"]), "n": r["n"]}
        for r in active.values("kind").annotate(n=Count("id")).order_by("-n")
    ]
    return {
        "headcount": active.count(),
        "by_kind": by_kind,
        "departments": Department.objects.for_branch(branch).annotate(n=Count("employees")).order_by("code"),
        "expiring": expiring_licenses(branch)[:10],
        "alert_days": settings.HR_LICENSE_ALERT_DAYS,
        "pending_leave": leave_requests(branch).filter(status="requested").order_by("start_date")[:8],
        "attendance": attendance_today(branch),
        "payroll": PayrollRun.objects.for_branch(branch)
        .exclude(status="cancelled")
        .order_by("-year", "-month")
        .first(),
        "today": timezone.localdate(),
    }
