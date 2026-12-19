import datetime as dt

from asgiref.sync import async_to_sync
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.hr.models import Doctor

from .models import Appointment, DoctorLeave, DoctorSchedule

TRANSITIONS = {
    "booked": {"confirmed", "arrived", "cancelled", "no_show"},
    "confirmed": {"arrived", "cancelled", "no_show"},
    "arrived": {"in_consultation", "cancelled", "no_show"},
    "in_consultation": {"finished"},
    "finished": set(),
    "no_show": set(),
    "cancelled": set(),
}


def _aware(day, time):
    return timezone.make_aware(dt.datetime.combine(day, time))


def doctor_on_leave(doctor, day):
    return DoctorLeave.objects.filter(doctor=doctor, date_from__lte=day, date_to__gte=day).exists()


def available_slots(doctor, day, clinic=None):
    """Free start times for ``doctor`` on ``day`` according to their schedule, leave and bookings."""
    if doctor_on_leave(doctor, day):
        return []
    schedules = DoctorSchedule.objects.filter(doctor=doctor, weekday=day.weekday(), is_active=True)
    if clinic is not None:
        schedules = schedules.filter(clinic=clinic)
    taken = list(
        Appointment.objects.filter(doctor=doctor, start__date=day, kind="scheduled")
        .exclude(status__in=["cancelled", "no_show"])
        .values_list("start", "end")
    )
    now = timezone.now()
    slots = []
    for sch in schedules:
        cursor, end = _aware(day, sch.start_time), _aware(day, sch.end_time)
        step = dt.timedelta(minutes=sch.slot_minutes)
        while cursor + step <= end:
            if cursor > now and not any(s < cursor + step and cursor < e for s, e in taken):
                slots.append({"start": cursor, "end": cursor + step, "clinic_id": sch.clinic_id})
            cursor += step
    return slots


def _check_within_schedule(doctor, start, end):
    local_start, local_end = timezone.localtime(start), timezone.localtime(end)
    if doctor_on_leave(doctor, local_start.date()):
        raise ValidationError(_("The doctor is on leave that day."))
    ok = DoctorSchedule.objects.filter(
        doctor=doctor,
        weekday=local_start.weekday(),
        is_active=True,
        start_time__lte=local_start.time(),
        end_time__gte=local_end.time(),
    ).exists()
    if not ok:
        raise ValidationError(_("The time is outside the doctor's working hours."))


def _check_overlap(doctor, start, end, exclude_pk=None):
    clash = Appointment.objects.filter(doctor=doctor, kind="scheduled", start__lt=end, end__gt=start).exclude(
        status__in=["cancelled", "no_show"]
    )
    if exclude_pk:
        clash = clash.exclude(pk=exclude_pk)
    if clash.exists():
        raise ValidationError(_("The doctor already has an appointment at this time."))


@transaction.atomic
def book_appointment(
    *,
    patient,
    doctor,
    clinic,
    start,
    end=None,
    branch=None,
    source="reception",
    notes="",
    is_follow_up=False,
    enforce_schedule=True,
    notify=True,
):
    # Lock the doctor row so two receptionists cannot grab the same slot concurrently.
    doctor = Doctor.objects.select_for_update().get(pk=doctor.pk)
    if end is None:
        sch = DoctorSchedule.objects.filter(doctor=doctor, clinic=clinic).first()
        end = start + dt.timedelta(minutes=sch.slot_minutes if sch else 15)
    if start < timezone.now() - dt.timedelta(minutes=5):
        raise ValidationError(_("Cannot book in the past."))
    if enforce_schedule:
        _check_within_schedule(doctor, start, end)
    _check_overlap(doctor, start, end)
    try:
        with transaction.atomic():
            appt = Appointment.objects.create(
                branch=branch or clinic.branch,
                patient=patient,
                doctor=doctor,
                clinic=clinic,
                start=start,
                end=end,
                source=source,
                notes=notes,
                is_follow_up=is_follow_up,
            )
    except IntegrityError:
        raise ValidationError(_("The doctor already has an appointment at this time."))
    if notify:
        _notify(appt, "appointment_booked")
    return appt


@transaction.atomic
def reschedule(appt, start, end=None, doctor=None):
    if appt.status not in ("booked", "confirmed"):
        raise ValidationError(_("Only upcoming appointments can be moved."))
    doctor = doctor or appt.doctor
    end = end or start + (appt.end - appt.start)
    _check_within_schedule(doctor, start, end)
    _check_overlap(doctor, start, end, exclude_pk=appt.pk)
    appt.start, appt.end, appt.doctor = start, end, doctor
    appt.reminder_24h_sent = appt.reminder_2h_sent = False
    try:
        with transaction.atomic():
            appt.save()
    except IntegrityError:
        raise ValidationError(_("The doctor already has an appointment at this time."))
    return appt


def _transition(appt, status):
    if status not in TRANSITIONS[appt.status]:
        raise ValidationError(
            _("Cannot change status from %(a)s to %(b)s.")
            % {"a": appt.get_status_display(), "b": dict(Appointment.STATUS)[status]}
        )
    appt.status = status


def _next_queue_number(clinic, day):
    last = (
        Appointment.objects.select_for_update()
        .filter(clinic=clinic, start__date=day)
        .aggregate(m=Max("queue_number"))["m"]
    )
    return (last or 0) + 1


@transaction.atomic
def check_in(appt):
    _transition(appt, "arrived")
    appt.checked_in_at = timezone.now()
    appt.queue_number = _next_queue_number(appt.clinic, timezone.localdate())
    appt.save()
    broadcast_refresh(appt.branch_id)
    return appt


@transaction.atomic
def register_walk_in(*, patient, doctor, clinic, branch=None, notes=""):
    now = timezone.now()
    appt = Appointment.objects.create(
        branch=branch or clinic.branch,
        patient=patient,
        doctor=doctor,
        clinic=clinic,
        start=now,
        end=now + dt.timedelta(minutes=15),
        kind="walk_in",
        status="arrived",
        checked_in_at=now,
        notes=notes,
        queue_number=_next_queue_number(clinic, timezone.localdate()),
    )
    broadcast_refresh(appt.branch_id)
    return appt


def call_patient(appt):
    if appt.status not in ("arrived", "in_consultation"):
        raise ValidationError(_("Only arrived patients can be called."))
    appt.called_at = timezone.now()
    appt.save(update_fields=["called_at", "updated_at"])
    broadcast_call(appt)
    return appt


@transaction.atomic
def start_consultation(appt):
    _transition(appt, "in_consultation")
    appt.started_at = timezone.now()
    appt.called_at = appt.called_at or appt.started_at
    appt.save()
    from apps.emr.services import open_visit_for_appointment

    visit = open_visit_for_appointment(appt)
    broadcast_refresh(appt.branch_id)
    return visit


def finish(appt):
    _transition(appt, "finished")
    appt.finished_at = timezone.now()
    appt.save()
    broadcast_refresh(appt.branch_id)
    return appt


def confirm(appt):
    _transition(appt, "confirmed")
    appt.save()
    return appt


def cancel(appt, reason=""):
    _transition(appt, "cancelled")
    appt.cancel_reason = reason
    appt.save()
    _notify(appt, "appointment_cancelled")
    broadcast_refresh(appt.branch_id)
    return appt


def mark_no_show(appt):
    _transition(appt, "no_show")
    appt.save()
    return appt


def _notify(appt, code):
    from apps.notifications.services import notify_patient

    local = timezone.localtime(appt.start)
    notify_patient(
        appt.patient,
        code,
        {
            "doctor": appt.doctor.display_name,
            "clinic": appt.clinic.name,
            "date": local.strftime("%Y-%m-%d"),
            "time": local.strftime("%H:%M"),
            "number": appt.number,
        },
    )


def send_due_reminders(now=None):
    """Send 24h and 2h reminders once each; safe to run every few minutes."""
    now = now or timezone.now()
    sent = 0
    for flag, delta, code in (
        ("reminder_24h_sent", dt.timedelta(hours=24), "appointment_reminder_24h"),
        ("reminder_2h_sent", dt.timedelta(hours=2), "appointment_reminder_2h"),
    ):
        due = Appointment.objects.filter(
            status__in=["booked", "confirmed"], kind="scheduled", start__gt=now, start__lte=now + delta, **{flag: False}
        ).select_related("patient", "doctor", "clinic")
        for appt in due:
            if flag == "reminder_24h_sent" and appt.start <= now + dt.timedelta(hours=2):
                Appointment.objects.filter(pk=appt.pk).update(reminder_24h_sent=True)
                continue
            _notify(appt, code)
            Appointment.objects.filter(pk=appt.pk).update(**{flag: True})
            sent += 1
    return sent


def _group_send(branch_id, message):
    try:
        from channels.layers import get_channel_layer

        layer = get_channel_layer()
        if layer is not None:
            async_to_sync(layer.group_send)(f"queue_{branch_id}", message)
    except Exception:  # the waiting screen also polls, so a missed push is harmless
        pass


def broadcast_call(appt):
    _group_send(
        appt.branch_id,
        {
            "type": "queue.call",
            "payload": {
                "type": "call",
                "number": appt.queue_number,
                "clinic": appt.clinic.name_ar,
                "clinic_en": appt.clinic.name_en or appt.clinic.name_ar,
                "room": appt.clinic.room,
            },
        },
    )


def broadcast_refresh(branch_id):
    _group_send(branch_id, {"type": "queue.update"})
