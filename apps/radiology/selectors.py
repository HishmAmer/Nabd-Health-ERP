from django.db.models import Case, IntegerField, Value, When
from django.utils import timezone

from .models import RadOrder

WORKLIST_STAGES = {
    "schedule": ["ordered"],
    "perform": ["scheduled"],
    "report": ["performed"],
    "verify": ["reported"],
}


def worklist(branch, stage=None, modality=None):
    qs = RadOrder.objects.for_branch(branch).select_related("patient", "exam", "doctor")
    qs = (
        qs.filter(status__in=WORKLIST_STAGES[stage])
        if stage in WORKLIST_STAGES
        else qs.exclude(status__in=["verified", "cancelled"])
    )
    if modality:
        qs = qs.filter(exam__modality=modality)
    rank = Case(
        When(priority="stat", then=Value(0)),
        When(priority="urgent", then=Value(1)),
        default=Value(2),
        output_field=IntegerField(),
    )
    return qs.annotate(prio_rank=rank).order_by("prio_rank", "scheduled_at", "created_at")


def stage_counts(branch):
    qs = RadOrder.objects.for_branch(branch)
    return {stage: qs.filter(status__in=statuses).count() for stage, statuses in WORKLIST_STAGES.items()}


def todays_schedule(branch):
    today = timezone.localdate()
    return (
        RadOrder.objects.for_branch(branch)
        .filter(scheduled_at__date=today)
        .select_related("patient", "exam")
        .order_by("scheduled_at")
    )
