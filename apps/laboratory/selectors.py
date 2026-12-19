from decimal import Decimal

from django.db.models import Count, Q

from .models import LabOrder, LabOrderItem, ReferenceRange

WORKLIST_STAGES = {
    "collect": ["ordered"],
    "receive": ["collected"],
    "results": ["received", "in_progress"],
    "verify": ["resulted"],
}


def reference_range_for(test, patient):
    """Most specific range for the patient's sex and age: a sex-specific range beats an 'any' range."""
    age = patient.age if patient.age is not None else 30
    ranges = [
        r for r in test.ranges.all() if r.age_min_years <= age <= r.age_max_years and r.gender in ("", patient.gender)
    ]
    if not ranges:
        return None
    return sorted(ranges, key=lambda r: (r.gender == "", r.age_max_years - r.age_min_years))[0]


def flag_for(value: Decimal, rng: ReferenceRange | None):
    if rng is None or value is None:
        return ""
    if rng.critical_low is not None and value <= rng.critical_low:
        return "LL"
    if rng.critical_high is not None and value >= rng.critical_high:
        return "HH"
    if rng.low is not None and value < rng.low:
        return "L"
    if rng.high is not None and value > rng.high:
        return "H"
    return ""


def worklist(branch, stage=None, priority=None):
    qs = LabOrder.objects.for_branch(branch).select_related("patient", "doctor").exclude(status="cancelled")
    qs = qs.filter(status__in=WORKLIST_STAGES[stage]) if stage in WORKLIST_STAGES else qs.exclude(status="verified")
    if priority:
        qs = qs.filter(priority=priority)
    qs = qs.annotate(test_count=Count("items", filter=~Q(items__status="cancelled")))
    # STAT first, then urgent, then oldest.
    from django.db.models import Case, IntegerField, Value, When

    rank = Case(
        When(priority="stat", then=Value(0)),
        When(priority="urgent", then=Value(1)),
        default=Value(2),
        output_field=IntegerField(),
    )
    return qs.annotate(prio_rank=rank).order_by("prio_rank", "created_at")


def stage_counts(branch):
    qs = LabOrder.objects.for_branch(branch)
    return {stage: qs.filter(status__in=statuses).count() for stage, statuses in WORKLIST_STAGES.items()}


def patient_recent_results(patient, limit=12):
    return (
        LabOrderItem.objects.filter(order__patient=patient, order__status="verified")
        .select_related("test", "order")
        .order_by("-order__verified_at", "test__code")[:limit]
    )


def patient_result_series(patient, min_points=2):
    """Numeric results grouped per test for trend charts: {code: {name, unit, dates, values, low, high}}."""
    rows = (
        LabOrderItem.objects.filter(order__patient=patient, order__status="verified", numeric_value__isnull=False)
        .select_related("test", "order")
        .order_by("order__verified_at")
    )
    series = {}
    for r in rows:
        s = series.setdefault(r.test.code, {"name": str(r.test.name), "unit": r.unit, "dates": [], "values": []})
        s["dates"].append(r.order.verified_at.strftime("%Y-%m-%d"))
        s["values"].append(float(r.numeric_value))
    return {k: v for k, v in series.items() if len(v["values"]) >= min_points}


def turnaround_hours(branch, since):
    """Average hours from order to verification, for the lab dashboard."""
    from django.db.models import Avg, DurationField, ExpressionWrapper, F

    qs = LabOrder.objects.for_branch(branch).filter(status="verified", verified_at__gte=since)
    avg = qs.aggregate(t=Avg(ExpressionWrapper(F("verified_at") - F("created_at"), output_field=DurationField())))["t"]
    return round(avg.total_seconds() / 3600, 1) if avg else None
