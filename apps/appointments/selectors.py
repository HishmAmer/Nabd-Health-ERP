from django.db.models import Avg, Count, F, Q
from django.utils import timezone

from .models import Appointment


def today_queue(branch=None, clinic=None, doctor=None, day=None):
    day = day or timezone.localdate()
    qs = Appointment.objects.for_branch(branch).filter(start__date=day).select_related("patient", "doctor", "clinic")
    if clinic:
        qs = qs.filter(clinic=clinic)
    if doctor:
        qs = qs.filter(doctor=doctor)
    return qs


def waiting_board(branch, day=None):
    """Data for the public waiting screen: last called per clinic + who is next."""
    qs = today_queue(branch, day=day).filter(status__in=["arrived", "in_consultation"])
    called = qs.filter(called_at__isnull=False).order_by("-called_at")
    waiting = qs.filter(status="arrived", called_at__isnull=True).order_by("queue_number")
    return {"called": list(called[:8]), "waiting": list(waiting[:12])}


def calendar_events(start, end, branch=None, doctor=None, clinic=None):
    qs = (
        Appointment.objects.for_branch(branch)
        .filter(start__lt=end, end__gt=start)
        .exclude(status="cancelled")
        .select_related("patient", "doctor", "clinic")
    )
    if doctor:
        qs = qs.filter(doctor_id=doctor)
    if clinic:
        qs = qs.filter(clinic_id=clinic)
    return qs


def average_wait_minutes(qs):
    data = qs.filter(checked_in_at__isnull=False, started_at__isnull=False).aggregate(
        avg=Avg(F("started_at") - F("checked_in_at"))
    )
    return int(data["avg"].total_seconds() // 60) if data["avg"] else 0


def no_show_rate(qs):
    data = qs.filter(kind="scheduled").aggregate(total=Count("id"), ns=Count("id", filter=Q(status="no_show")))
    return round(100 * data["ns"] / data["total"], 1) if data["total"] else 0
