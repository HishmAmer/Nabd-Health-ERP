from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import Addendum, Diagnosis, ICD10Code, NoteTemplate, Prescription, PrescriptionItem, Referral, Visit
from .signals import visit_opened, visit_signed

VITAL_FIELDS = ["bp_systolic", "bp_diastolic", "pulse", "temperature", "weight", "height", "spo2", "respiratory_rate"]
NOTE_FIELDS = ["chief_complaint", "history", "examination", "assessment", "plan", "follow_up_date", "template"]
BLOCKING = {"major", "contraindicated", "allergy"}


def is_treating_doctor(user, visit):
    employee = getattr(user, "employee", None)
    return user.is_superuser or (employee is not None and employee.pk == visit.doctor_id)


def can_edit_notes(user, visit):
    return not visit.is_locked and user.has_perm("emr.change_visit") and is_treating_doctor(user, visit)


def can_edit_vitals(user, visit):
    return not visit.is_locked and user.has_perm("emr.change_visit")


@transaction.atomic
def open_visit(*, patient, doctor, clinic, branch=None, appointment=None):
    template = NoteTemplate.objects.filter(specialty_id=clinic.specialty_id, is_active=True).first()
    visit = Visit.objects.create(
        branch=branch or clinic.branch,
        patient=patient,
        doctor=doctor,
        clinic=clinic,
        appointment=appointment,
        template=template,
    )
    if template:
        visit.history, visit.examination, visit.plan = template.history, template.examination, template.plan
        visit.save(update_fields=["history", "examination", "plan"])
    transaction.on_commit(lambda: visit_opened.send(sender=Visit, visit=visit))
    return visit


def open_visit_for_appointment(appt):
    existing = Visit.objects.filter(appointment=appt).first()
    if existing:
        return existing
    return open_visit(
        patient=appt.patient, doctor=appt.doctor, clinic=appt.clinic, branch=appt.branch, appointment=appt
    )


def update_visit(visit, user, data):
    if visit.is_locked:
        raise ValidationError(_("This visit is signed. Add an addendum instead."))
    changed = []
    if any(k in data for k in NOTE_FIELDS):
        if not can_edit_notes(user, visit):
            raise PermissionDenied
        for k in NOTE_FIELDS:
            if k in data:
                setattr(visit, k, data[k])
                changed.append(k)
    if any(k in data for k in VITAL_FIELDS):
        if not can_edit_vitals(user, visit):
            raise PermissionDenied
        for k in VITAL_FIELDS:
            if k in data:
                setattr(visit, k, data[k])
                changed.append(k)
    visit.save()
    return visit


def apply_template(visit, user, template):
    if not can_edit_notes(user, visit):
        raise PermissionDenied
    visit.template = template
    for field in ("history", "examination", "plan"):
        if not getattr(visit, field).strip():
            setattr(visit, field, getattr(template, field))
    visit.save()
    return visit


def add_diagnosis(visit, user, code: ICD10Code, primary=False, notes=""):
    if not can_edit_notes(user, visit):
        raise PermissionDenied
    if primary or not visit.diagnoses.exists():
        visit.diagnoses.update(is_primary=False)
        primary = True
    dx, _ = Diagnosis.objects.update_or_create(visit=visit, code=code, defaults={"is_primary": primary, "notes": notes})
    return dx


def remove_diagnosis(dx, user):
    if not can_edit_notes(user, dx.visit):
        raise PermissionDenied
    visit, was_primary = dx.visit, dx.is_primary
    dx.delete()
    if was_primary:
        first = visit.diagnoses.first()
        if first:
            first.is_primary = True
            first.save(update_fields=["is_primary"])


@transaction.atomic
def sign_visit(visit, user):
    if visit.is_locked:
        raise ValidationError(_("Already signed."))
    if not is_treating_doctor(user, visit):
        raise PermissionDenied
    if not visit.diagnoses.exists():
        raise ValidationError(_("Add at least one diagnosis before signing."))
    visit.status, visit.signed_at, visit.signed_by = "signed", timezone.now(), user
    visit.save()
    appt = visit.appointment
    if appt and appt.status == "in_consultation":
        from apps.appointments.services import finish

        finish(appt)
    visit_signed.send(sender=Visit, visit=visit)
    return visit


def add_addendum(visit, user, text):
    if not visit.is_locked:
        raise ValidationError(_("Edit the visit directly while it is open."))
    if not (is_treating_doctor(user, visit) or user.has_perm("emr.approve_visit")):
        raise PermissionDenied
    if not text.strip():
        raise ValidationError(_("Write the addendum text."))
    return Addendum.objects.create(visit=visit, text=text.strip(), author=user)


@dataclass
class Warning:
    level: str  # minor | moderate | major | contraindicated | allergy | duplicate
    message: str

    @property
    def blocking(self):
        return self.level in BLOCKING


def _generic(item):
    return (item.generic_name or item.name_en or item.name_ar).strip().lower()


def check_prescription_safety(patient, items, exclude_prescription=None):
    """Allergy, interaction and duplicate-therapy checks for a set of drugs about to be prescribed."""
    from apps.pharmacy.models import DrugInteraction

    warnings = []
    allergies = [a.lower() for a in patient.allergies.filter(kind="drug").values_list("allergen", flat=True)]
    for item in items:
        haystack = " ".join(filter(None, [item.generic_name, item.allergy_class, item.name_en, item.name_ar])).lower()
        for allergen in allergies:
            if allergen and allergen in haystack:
                warnings.append(
                    Warning(
                        "allergy",
                        _("%(drug)s: patient is allergic to %(allergen)s.") % {"drug": item, "allergen": allergen},
                    )
                )
    recent = PrescriptionItem.objects.filter(
        prescription__patient=patient,
        prescription__status__in=["active", "partially_dispensed", "dispensed"],
        prescription__created_at__gte=timezone.now() - timezone.timedelta(days=30),
    ).select_related("item")
    if exclude_prescription is not None:
        recent = recent.exclude(prescription=exclude_prescription)
    current = {_generic(i): i for i in items}
    existing = {_generic(r.item): r.item for r in recent}
    for g in current:
        if g in existing:
            warnings.append(
                Warning("duplicate", _("%(drug)s is already in an active prescription.") % {"drug": current[g]})
            )
    names = sorted(set(current) | set(existing))
    pairs = [(a, b) for i, a in enumerate(names) for b in names[i + 1 :] if a in current or b in current]
    if pairs:
        cond = Q()
        for a, b in pairs:
            cond |= Q(drug_a=a, drug_b=b)
        for inter in DrugInteraction.objects.filter(cond):
            warnings.append(Warning(inter.severity, f"{inter.drug_a} + {inter.drug_b}: {inter.description}"))
    order = ["allergy", "contraindicated", "major", "moderate", "duplicate", "minor"]
    return sorted(warnings, key=lambda w: order.index(w.level))


class PrescriptionBlocked(ValidationError):
    def __init__(self, warnings):
        self.warnings = warnings
        super().__init__(_("Review the safety warnings and give a reason to continue."))


def default_quantity(frequency, duration_days):
    return Decimal(PrescriptionItem.PER_DAY.get(frequency, 1) * max(duration_days, 1))


@transaction.atomic
def create_prescription(visit, user, lines, notes="", override_reason=""):
    """``lines`` are dicts with item, dose, frequency, route, duration_days, quantity?, instructions."""
    if not can_edit_notes(user, visit):
        raise PermissionDenied
    if not lines:
        raise ValidationError(_("Add at least one drug."))
    warnings = check_prescription_safety(visit.patient, [ln["item"] for ln in lines])
    if any(w.blocking for w in warnings) and not override_reason.strip():
        raise PrescriptionBlocked(warnings)
    rx = Prescription.objects.create(
        branch=visit.branch,
        visit=visit,
        patient=visit.patient,
        doctor=visit.doctor,
        notes=notes,
        override_reason=override_reason.strip(),
    )
    for ln in lines:
        qty = ln.get("quantity") or default_quantity(ln.get("frequency", "bid"), ln.get("duration_days", 5))
        PrescriptionItem.objects.create(
            prescription=rx,
            item=ln["item"],
            dose=ln.get("dose") or "1",
            frequency=ln.get("frequency", "bid"),
            route=ln.get("route", "oral"),
            duration_days=ln.get("duration_days", 5),
            quantity=qty,
            instructions=ln.get("instructions", ""),
        )
    return rx, warnings


def cancel_prescription(rx, user):
    if rx.status != "active":
        raise ValidationError(_("Only prescriptions that were not dispensed can be cancelled."))
    if not is_treating_doctor(user, rx.visit):
        raise PermissionDenied
    rx.status = "cancelled"
    rx.save(update_fields=["status", "updated_at"])
    return rx


def create_referral(visit, user, to_clinic, reason, to_doctor=None, urgency="routine"):
    if not is_treating_doctor(user, visit):
        raise PermissionDenied
    return Referral.objects.create(
        visit=visit, patient=visit.patient, to_clinic=to_clinic, to_doctor=to_doctor, reason=reason, urgency=urgency
    )


def load_icd10(path=None):
    """Load the bundled common-codes list or a full ICD-10 TSV (code, English, Arabic)."""
    from pathlib import Path

    path = Path(path) if path else Path(__file__).parent / "data" / "icd10_common.tsv"
    created = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or not parts[0].strip():
            continue
        code = parts[0].strip()
        _obj, was_created = ICD10Code.objects.update_or_create(
            code=code,
            defaults={
                "title_en": parts[1].strip(),
                "title_ar": parts[2].strip() if len(parts) > 2 else "",
                "chapter": code[0],
            },
        )
        created += was_created
    return created
