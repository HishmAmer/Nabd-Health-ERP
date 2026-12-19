from django.db.models import Q
from django.utils.translation import gettext as _

from .models import ICD10Code, Visit


def search_icd10(q, limit=15):
    q = (q or "").strip()
    if not q:
        return ICD10Code.objects.none()
    return ICD10Code.objects.filter(Q(code__istartswith=q) | Q(title_en__icontains=q) | Q(title_ar__icontains=q))[
        :limit
    ]


def patient_timeline(patient, limit=100):
    """Visits, prescriptions, lab and radiology orders merged on one time axis (newest first)."""
    events = []
    for v in patient.visits.select_related("doctor", "clinic").prefetch_related("diagnoses__code")[:limit]:
        dx = ", ".join(str(d.code.code) for d in v.diagnoses.all())
        events.append(
            {
                "at": v.started_at,
                "kind": "visit",
                "icon": "stethoscope",
                "title": _("Visit") + f" · {v.clinic}",
                "sub": f"{v.doctor}" + (f" · {dx}" if dx else ""),
                "url": f"/emr/visit/{v.pk}/",
                "status": v.status,
                "status_label": v.get_status_display(),
            }
        )
    for rx in patient.prescriptions.select_related("doctor").prefetch_related("items__item")[:limit]:
        events.append(
            {
                "at": rx.created_at,
                "kind": "rx",
                "icon": "pill",
                "title": _("Prescription") + f" {rx.number}",
                "sub": "، ".join(str(i.item) for i in rx.items.all()),
                "url": f"/emr/prescription/{rx.pk}/",
                "status": rx.status,
                "status_label": rx.get_status_display(),
            }
        )
    if hasattr(patient, "lab_orders"):
        for o in patient.lab_orders.prefetch_related("items__test")[:limit]:
            events.append(
                {
                    "at": o.created_at,
                    "kind": "lab",
                    "icon": "flask-conical",
                    "title": _("Lab order") + f" {o.number}",
                    "sub": "، ".join(i.test.code for i in o.items.all()),
                    "url": f"/lab/laborder/{o.pk}/",
                    "status": o.status,
                    "status_label": o.get_status_display(),
                }
            )
    if hasattr(patient, "rad_orders"):
        for o in patient.rad_orders.select_related("exam")[:limit]:
            events.append(
                {
                    "at": o.created_at,
                    "kind": "rad",
                    "icon": "scan-line",
                    "title": _("Radiology") + f" · {o.exam}",
                    "sub": o.number,
                    "url": f"/radiology/radorder/{o.pk}/",
                    "status": o.status,
                    "status_label": o.get_status_display(),
                }
            )
    return sorted(events, key=lambda e: e["at"], reverse=True)[:limit]


def patient_vitals_series(patient):
    rows = (
        Visit.objects.filter(patient=patient)
        .order_by("started_at")
        .values("started_at", "bp_systolic", "bp_diastolic", "pulse", "weight", "temperature", "spo2", "bmi")
    )
    series = {k: [] for k in ("bp_systolic", "bp_diastolic", "pulse", "weight", "temperature", "spo2", "bmi")}
    dates = []
    for r in rows:
        dates.append(r["started_at"].strftime("%Y-%m-%d"))
        for k in series:
            series[k].append(float(r[k]) if r[k] is not None else None)
    return {"dates": dates, **series}


def doctor_open_visits(doctor):
    return Visit.objects.filter(doctor=doctor, status="open").select_related("patient", "clinic")


def last_vitals(patient):
    return (
        Visit.objects.filter(patient=patient)
        .exclude(bp_systolic__isnull=True, pulse__isnull=True, weight__isnull=True)
        .order_by("-started_at")
        .first()
    )
