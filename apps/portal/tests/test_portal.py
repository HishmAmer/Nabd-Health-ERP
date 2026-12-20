import datetime as dt
import re

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone, translation

from apps.appointments.models import Appointment
from apps.billing import services as billing
from apps.laboratory import services as lab
from apps.laboratory.catalogue import load_catalogue
from apps.laboratory.models import LabTest
from apps.notifications.models import Message
from apps.portal import services
from apps.portal.models import PortalCode, PortalLogin
from tests.factories import ClinicFactory, DoctorFactory, PatientFactory, ScheduleFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def patient():
    return PatientFactory(mobile="0551234567", national_id="1012345678", date_of_birth=dt.date(1990, 5, 4))


def _code_for(patient):
    body = Message.objects.filter(recipient=patient.mobile, template_code="portal_otp").latest("created_at").body
    return re.search(r"\d{6}", body).group(0)


def _signed_in(patient):
    c = Client()
    c.post(reverse("portal:login"), {"mobile": "+966 55 123 4567", "identifier": "1012345678"})
    c.post(reverse("portal:verify"), {"code": _code_for(patient)})
    return c


def test_sign_in_with_code(patient):
    c = Client()
    assert c.get(reverse("portal:home")).url.startswith(reverse("portal:login"))
    resp = c.post(reverse("portal:login"), {"mobile": "0551234567", "identifier": "1990-05-04"})
    assert resp.status_code == 302 and resp.url.startswith(reverse("portal:verify"))
    code = _code_for(patient)
    assert PortalCode.objects.get().code_hash != code  # stored hashed
    wrong = "000000" if code != "000000" else "111111"
    assert c.post(reverse("portal:verify"), {"code": wrong}).status_code == 200
    resp = c.post(reverse("portal:verify"), {"code": code})
    assert resp.status_code == 302 and resp.url == reverse("portal:home")
    assert c.get(reverse("portal:home")).status_code == 200
    assert PortalLogin.objects.filter(patient=patient).count() == 1
    c.post(reverse("portal:logout"))
    assert c.get(reverse("portal:home")).status_code == 302


def test_unknown_details_look_the_same(patient):
    c = Client()
    resp = c.post(reverse("portal:login"), {"mobile": "0551234567", "identifier": "9999999999"})
    assert resp.status_code == 302 and resp.url.startswith(reverse("portal:verify"))
    assert not Message.objects.exists()
    assert c.post(reverse("portal:verify"), {"code": "123456"}).status_code == 200


def test_code_rules(patient, settings):
    row = services.request_code("0551234567", "1012345678")
    code = _code_for(patient)
    for _ in range(services.MAX_CODE_ATTEMPTS):
        assert services.verify_code(row.pk, "000000" if code != "000000" else "111111") is None
    assert services.verify_code(row.pk, code) is None  # locked after too many tries
    row = services.request_code("0551234567", "1012345678")
    code = _code_for(patient)
    assert services.verify_code(row.pk, code) == patient
    assert services.verify_code(row.pk, code) is None  # single use
    row = services.request_code("0551234567", "1012345678")
    PortalCode.objects.filter(pk=row.pk).update(expires_at=timezone.now() - dt.timedelta(seconds=1))
    assert services.verify_code(row.pk, _code_for(patient)) is None


def test_request_rate_limit(patient, settings):
    c = Client()
    for _ in range(settings.PORTAL_OTP_MAX_PER_HOUR):
        c.post(reverse("portal:login"), {"mobile": "0551234567", "identifier": "1012345678"})
    resp = c.post(reverse("portal:login"), {"mobile": "0551234567", "identifier": "1012345678"})
    with translation.override(settings.LANGUAGE_CODE):
        expected = translation.gettext("Too many attempts. Try again in an hour.")
    assert resp.status_code == 200 and expected in resp.content.decode()
    assert Message.objects.count() == settings.PORTAL_OTP_MAX_PER_HOUR


def test_idle_timeout_and_safe_next(patient):
    c = Client()
    c.post(
        reverse("portal:login") + "?next=https://evil.example/", {"mobile": "0551234567", "identifier": "1012345678"}
    )
    resp = c.post(reverse("portal:verify") + "?next=https://evil.example/", {"code": _code_for(patient)})
    assert resp.url == reverse("portal:home")
    session = c.session
    session[services.SEEN_KEY] = int(timezone.now().timestamp()) - 3600
    session.save()
    assert c.get(reverse("portal:results")).status_code == 302


def test_records_are_private(patient, branch, make_user):
    load_catalogue()
    tech, cashier = make_user("lab_tech"), make_user("cashier")
    other = PatientFactory()
    tests = LabTest.objects.filter(code__in=["HGB"])
    mine = lab.create_lab_order(patient=patient, user=tech, tests=tests, branch=branch)
    theirs = lab.create_lab_order(patient=other, user=tech, tests=tests, branch=branch)
    for order in (mine, theirs):
        lab.advance(order, tech, "collect")
        lab.advance(order, tech, "receive")
        item = order.items.get()
        lab.enter_results(order, tech, {item.pk: "14"})
        lab.verify_order(order, tech)
    issued = billing.open_draft_invoice(patient, branch)
    billing.raise_charge(
        branch=branch, patient=patient, category="procedure", code="X", description="خدمة", price=100, invoice=issued
    )
    billing.issue_invoice(issued, cashier)
    draft = billing.open_draft_invoice(patient, branch)
    assert draft.pk != issued.pk
    c = _signed_in(patient)
    assert c.get(reverse("portal:results")).status_code == 200
    assert c.get(reverse("portal:lab_pdf", args=[mine.pk]))["Content-Type"] == "application/pdf"
    assert c.get(reverse("portal:lab_pdf", args=[theirs.pk])).status_code == 404
    assert c.get(reverse("portal:invoices")).status_code == 200
    assert c.get(reverse("portal:invoice_pdf", args=[issued.pk]))["Content-Type"] == "application/pdf"
    assert c.get(reverse("portal:invoice_pdf", args=[draft.pk])).status_code == 404
    assert c.get(reverse("portal:prescriptions")).status_code == 200


def test_book_and_cancel(patient, branch):
    clinic = ClinicFactory(branch=branch)
    doctor = DoctorFactory(branch=branch)
    tomorrow = timezone.localdate() + dt.timedelta(days=1)
    ScheduleFactory(doctor=doctor, clinic=clinic, branch=branch, weekday=tomorrow.weekday())
    c = _signed_in(patient)
    assert c.get(reverse("portal:book")).status_code == 200
    assert c.get(reverse("portal:book") + f"?clinic={clinic.pk}&doctor={doctor.pk}").status_code == 200
    resp = c.get(reverse("portal:slots") + f"?clinic={clinic.pk}&doctor={doctor.pk}&date={tomorrow.isoformat()}")
    assert resp.status_code == 200
    slot = resp.context["slots"][3]
    resp = c.post(
        reverse("portal:book") + f"?clinic={clinic.pk}", {"doctor": doctor.pk, "start": slot["start"].isoformat()}
    )
    assert resp.status_code == 302
    appt = Appointment.objects.get(patient=patient)
    assert appt.source == "portal" and appt.start == slot["start"]
    # the same slot is gone
    resp = c.post(
        reverse("portal:book") + f"?clinic={clinic.pk}", {"doctor": doctor.pk, "start": slot["start"].isoformat()}
    )
    assert Appointment.objects.filter(patient=patient).count() == 1
    assert c.get(reverse("portal:appointments")).status_code == 200
    c.post(reverse("portal:appointment_cancel", args=[appt.pk]))
    appt.refresh_from_db()
    assert appt.status == "cancelled"
    soon = Appointment.objects.create(
        branch=branch,
        patient=patient,
        doctor=doctor,
        clinic=clinic,
        start=timezone.now() + dt.timedelta(hours=1),
        end=timezone.now() + dt.timedelta(hours=1, minutes=15),
    )
    c.post(reverse("portal:appointment_cancel", args=[soon.pk]))
    soon.refresh_from_db()
    assert soon.status == "booked"
    other = Appointment.objects.create(
        branch=branch,
        patient=PatientFactory(),
        doctor=doctor,
        clinic=clinic,
        start=timezone.now() + dt.timedelta(days=3),
        end=timezone.now() + dt.timedelta(days=3, minutes=15),
    )
    assert c.post(reverse("portal:appointment_cancel", args=[other.pk])).status_code == 404
