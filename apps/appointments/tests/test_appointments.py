import datetime as dt

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.appointments import services
from apps.appointments.models import Appointment, DoctorLeave
from tests.factories import ClinicFactory, DoctorFactory, PatientFactory, ScheduleFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup(branch):
    clinic = ClinicFactory(branch=branch)
    doctor = DoctorFactory(branch=branch)
    day = timezone.localdate() + dt.timedelta(days=1)
    for wd in range(7):
        ScheduleFactory(doctor=doctor, clinic=clinic, weekday=wd)
    return {"clinic": clinic, "doctor": doctor, "day": day, "branch": branch}


def at(day, hh, mm=0):
    return timezone.make_aware(dt.datetime.combine(day, dt.time(hh, mm)))


def book(s, hh, mm=0, **kw):
    return services.book_appointment(
        patient=kw.pop("patient", None) or PatientFactory(),
        doctor=s["doctor"],
        clinic=s["clinic"],
        start=at(s["day"], hh, mm),
        **kw,
    )


def test_book_sets_end_from_slot_length(setup):
    appt = book(setup, 10)
    assert appt.end - appt.start == dt.timedelta(minutes=15)
    assert appt.number.startswith("APT-")


def test_double_booking_is_rejected_by_service(setup):
    book(setup, 10)
    with pytest.raises(ValidationError):
        book(setup, 10, 5)


def test_double_booking_is_rejected_by_database(setup):
    a = book(setup, 11)
    with pytest.raises(IntegrityError), transaction.atomic():
        Appointment.objects.create(
            branch=a.branch,
            patient=a.patient,
            doctor=a.doctor,
            clinic=a.clinic,
            start=a.start + dt.timedelta(minutes=5),
            end=a.end + dt.timedelta(minutes=5),
        )


def test_cancelled_slot_can_be_rebooked(setup):
    a = book(setup, 12)
    services.cancel(a)
    assert book(setup, 12).pk != a.pk


def test_outside_schedule_rejected(setup):
    with pytest.raises(ValidationError):
        book(setup, 21)


def test_leave_blocks_booking_and_slots(setup):
    DoctorLeave.objects.create(doctor=setup["doctor"], date_from=setup["day"], date_to=setup["day"])
    assert services.available_slots(setup["doctor"], setup["day"]) == []
    with pytest.raises(ValidationError):
        book(setup, 10)


def test_available_slots_exclude_booked(setup):
    before = len(services.available_slots(setup["doctor"], setup["day"]))
    book(setup, 9)
    assert len(services.available_slots(setup["doctor"], setup["day"])) == before - 1


def test_check_in_assigns_queue_numbers_and_walk_in_follows(setup):
    s = {**setup, "day": timezone.localdate()}
    now = timezone.localtime()
    a = services.book_appointment(
        patient=PatientFactory(),
        doctor=s["doctor"],
        clinic=s["clinic"],
        start=now + dt.timedelta(minutes=30),
        enforce_schedule=False,
    )
    services.check_in(a)
    w = services.register_walk_in(patient=PatientFactory(), doctor=s["doctor"], clinic=s["clinic"])
    assert a.queue_number == 1 and w.queue_number == 2
    assert w.status == "arrived" and w.kind == "walk_in"


def test_invalid_transition(setup):
    a = book(setup, 13)
    with pytest.raises(ValidationError):
        services.finish(a)


def test_reschedule_checks_conflicts(setup):
    a, b = book(setup, 14), book(setup, 15)
    with pytest.raises(ValidationError):
        services.reschedule(b, a.start)
    services.reschedule(b, at(setup["day"], 16))
    b.refresh_from_db()
    assert timezone.localtime(b.start).hour == 16


def test_reminders_sent_once(setup):
    from apps.notifications.models import Message

    now = timezone.now()
    a = services.book_appointment(
        patient=PatientFactory(),
        doctor=setup["doctor"],
        clinic=setup["clinic"],
        start=now + dt.timedelta(hours=1, minutes=30),
        enforce_schedule=False,
        notify=False,
    )
    services.send_due_reminders(now)
    services.send_due_reminders(now)
    a.refresh_from_db()
    assert a.reminder_2h_sent and a.reminder_24h_sent
    assert Message.objects.filter(template_code="appointment_reminder_2h").count() == 1
    assert not Message.objects.filter(template_code="appointment_reminder_24h").exists()


def test_booking_view_and_events(client_for, setup):
    c = client_for("reception")
    p = PatientFactory()
    r = c.post(
        reverse("appointments:book"),
        {
            "patient": p.pk,
            "doctor": setup["doctor"].pk,
            "clinic": setup["clinic"].pk,
            "date": setup["day"],
            "slot": at(setup["day"], 10).isoformat(),
            "source": "reception",
        },
    )
    assert r.status_code == 302
    appt = Appointment.objects.get(patient=p)
    r = c.get(
        reverse("appointments:events"),
        {"start": at(setup["day"], 0).isoformat(), "end": at(setup["day"], 23).isoformat()},
    )
    assert any(e["id"] == appt.pk for e in r.json())
    r = c.get(reverse("appointments:slots"), {"doctor": setup["doctor"].pk, "date": setup["day"].isoformat()})
    assert r.status_code == 200


def test_move_endpoint(client_for, setup):
    a = book(setup, 10)
    c = client_for("reception")
    new = at(setup["day"], 17)
    r = c.post(
        reverse("appointments:move", args=[a.pk]),
        {"start": new.isoformat(), "end": (new + dt.timedelta(minutes=15)).isoformat()},
    )
    assert r.json()["ok"]


def test_queue_pages(client_for, setup):
    c = client_for("reception")
    assert c.get(reverse("appointments:queue")).status_code == 200
    assert c.get(reverse("appointments:calendar")).status_code == 200


def test_waiting_screen_is_public_and_hides_names(client, setup):
    a = services.register_walk_in(
        patient=PatientFactory(name_ar="اسم سري"), doctor=setup["doctor"], clinic=setup["clinic"]
    )
    r = client.get(reverse("appointments:display", args=[setup["branch"].code]))
    assert r.status_code == 200
    body = r.content.decode()
    assert "اسم سري" not in body and str(a.queue_number) in body


def test_lab_tech_cannot_book(client_for):
    assert client_for("lab_tech").get(reverse("appointments:book")).status_code == 403


def test_api_booking_conflict(client_for, setup):
    c = client_for("reception")
    a = book(setup, 10)
    r = c.post(
        "/api/v1/appointments/",
        {
            "patient": PatientFactory().pk,
            "doctor": setup["doctor"].pk,
            "clinic": setup["clinic"].pk,
            "start": a.start.isoformat(),
            "end": a.end.isoformat(),
        },
    )
    assert r.status_code == 400
