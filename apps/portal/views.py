import datetime as dt
import functools

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.appointments import services as appointments
from apps.appointments.models import Appointment
from apps.billing.models import Invoice
from apps.core.forms import StyledForm
from apps.core.models import Clinic
from apps.core.utils import client_ip
from apps.hr.models import Doctor

from . import services
from .services import RateLimited

VISIBLE_INVOICES = ("issued", "partially_paid", "paid")


class LoginForm(StyledForm):
    mobile = forms.CharField(label=_l("Mobile number"), max_length=20)
    identifier = forms.CharField(
        label=_l("ID number or date of birth"), max_length=30, help_text=_l("Date as YYYY-MM-DD")
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["mobile"].widget.attrs.update({"inputmode": "tel", "autocomplete": "tel", "dir": "ltr"})
        self.fields["identifier"].widget.attrs.update({"dir": "ltr", "autocomplete": "off"})


class CodeForm(StyledForm):
    code = forms.RegexField(label=_l("Code"), regex=r"^\s*\d{6}\s*$", max_length=8)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["code"].widget.attrs.update(
            {
                "inputmode": "numeric",
                "autocomplete": "one-time-code",
                "dir": "ltr",
                "class": "input text-center text-xl tracking-[0.5em]",
            }
        )


def portal_required(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        patient = services.current_patient(request)
        if patient is None:
            return redirect(f"{_url('portal:login')}?next={request.get_full_path()}")
        request.patient = patient
        return view(request, *args, **kwargs)

    return wrapper


def _url(name, *args):
    from django.urls import reverse

    return reverse(name, args=args)


def _safe_next(request):
    from django.utils.http import url_has_allowed_host_and_scheme

    nxt = request.GET.get("next") or request.POST.get("next") or ""
    ok = nxt.startswith("/portal/") and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()})
    return nxt if ok else _url("portal:home")


# --- sign in ---------------------------------------------------------------------------------------
def login(request):
    if services.current_patient(request):
        return redirect("portal:home")
    form = LoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            row = services.request_code(
                form.cleaned_data["mobile"], form.cleaned_data["identifier"], client_ip(request)
            )
        except RateLimited as exc:
            form.add_error(None, str(exc))
        else:
            # The same page follows whether or not the details matched, so the form cannot be used to probe.
            request.session[services.PENDING_KEY] = row.pk if row else None
            mobile = services._normalise_mobile(form.cleaned_data["mobile"])
            request.session["portal_mobile_hint"] = f"•••{mobile[-3:]}" if mobile else ""
            return redirect(f"{_url('portal:verify')}?next={_safe_next(request)}")
    return render(request, "portal/login.html", {"form": form, "next": request.GET.get("next", "")})


def verify(request):
    if services.PENDING_KEY not in request.session:
        return redirect("portal:login")
    form = CodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            patient = services.verify_code(
                request.session.get(services.PENDING_KEY), form.cleaned_data["code"], client_ip(request)
            )
        except RateLimited as exc:
            form.add_error(None, str(exc))
        else:
            if patient:
                nxt = _safe_next(request)
                services.sign_in(request, patient)
                return redirect(nxt)
            form.add_error("code", _("The code is wrong or has expired."))
    return render(
        request,
        "portal/verify.html",
        {
            "form": form,
            "hint": request.session.get("portal_mobile_hint", ""),
            "ttl": settings.PORTAL_OTP_TTL_SECONDS // 60,
        },
    )


@require_POST
def logout(request):
    services.sign_out(request)
    messages.info(request, _("You have signed out."))
    return redirect("portal:login")


# --- pages -----------------------------------------------------------------------------------------
@portal_required
def home(request):
    p = request.patient
    now = timezone.now()
    return render(
        request,
        "portal/home.html",
        {
            "upcoming": p.appointments.filter(start__gte=now, status__in=["booked", "confirmed"])
            .select_related("doctor", "clinic")
            .order_by("start")[:3],
            "lab": p.lab_orders.filter(status="verified").order_by("-created_at")[:3],
            "rad": p.rad_orders.filter(status="verified").select_related("exam").order_by("-created_at")[:3],
            "due": [i for i in p.invoices.filter(status__in=["issued", "partially_paid"]) if i.balance > 0],
            "active_rx": p.prescriptions.filter(status__in=["active", "partially_dispensed"]).count(),
        },
    )


@portal_required
def appointment_list(request):
    p = request.patient
    now = timezone.now()
    appts = p.appointments.select_related("doctor", "clinic", "branch").order_by("-start")
    upcoming = [a for a in appts if a.start >= now and a.status in ("booked", "confirmed")]
    upcoming.reverse()
    for a in upcoming:
        a.portal_can_cancel = services.can_cancel(a)
    past = [a for a in appts if a not in upcoming][:20]
    return render(
        request,
        "portal/appointments.html",
        {"upcoming": upcoming, "past": past, "cancel_hours": settings.PORTAL_CANCEL_HOURS},
    )


@portal_required
@require_POST
def appointment_cancel(request, pk):
    appt = get_object_or_404(Appointment, pk=pk, patient=request.patient)
    if not services.can_cancel(appt):
        messages.error(
            request,
            _("Appointments can be cancelled up to %(h)s hours ahead. Please call us.")
            % {"h": settings.PORTAL_CANCEL_HOURS},
        )
    else:
        appointments.cancel(appt, _("Cancelled by the patient in the portal"))
        messages.success(request, _("Appointment cancelled."))
    return redirect("portal:appointments")


def _bookable_clinics():
    return (
        Clinic.objects.filter(is_active=True, schedules__is_active=True)
        .select_related("branch", "specialty")
        .distinct()
    )


@portal_required
def book(request):
    clinics = _bookable_clinics()
    clinic = clinics.filter(pk=request.GET.get("clinic") or 0).first()
    doctors = (
        Doctor.objects.filter(schedules__clinic=clinic, schedules__is_active=True, status="active").distinct()
        if clinic
        else Doctor.objects.none()
    )
    today = timezone.localdate()
    last_day = today + dt.timedelta(days=settings.PORTAL_BOOKING_DAYS_AHEAD)
    ctx = {"clinics": clinics, "clinic": clinic, "doctors": doctors, "today": today, "last_day": last_day}
    if request.method == "POST":
        doctor = get_object_or_404(doctors, pk=request.POST.get("doctor"))
        start = parse_datetime(request.POST.get("start") or "")
        if start is None or not (today <= timezone.localtime(start).date() <= last_day):
            messages.error(request, _("Choose a time from the list."))
            return redirect(f"{_url('portal:book')}?clinic={clinic.pk}")
        slots = appointments.available_slots(doctor, timezone.localtime(start).date(), clinic)
        slot = next((s for s in slots if s["start"] == start), None)
        if slot is None:
            messages.error(request, _("That time was just taken. Please choose another."))
            return redirect(f"{_url('portal:book')}?clinic={clinic.pk}&doctor={doctor.pk}")
        try:
            appointments.book_appointment(
                patient=request.patient,
                doctor=doctor,
                clinic=clinic,
                start=slot["start"],
                end=slot["end"],
                source="portal",
            )
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
            return redirect(f"{_url('portal:book')}?clinic={clinic.pk}")
        messages.success(request, _("Your appointment is booked. We sent you a text message."))
        return redirect("portal:appointments")
    ctx["doctor"] = doctors.filter(pk=request.GET.get("doctor") or 0).first()
    return render(request, "portal/book.html", ctx)


@portal_required
def slots(request):
    clinic = get_object_or_404(_bookable_clinics(), pk=request.GET.get("clinic"))
    doctor = get_object_or_404(Doctor, pk=request.GET.get("doctor"), schedules__clinic=clinic, status="active")
    day = parse_date(request.GET.get("date") or "")
    today = timezone.localdate()
    if day is None or not (today <= day <= today + dt.timedelta(days=settings.PORTAL_BOOKING_DAYS_AHEAD)):
        raise Http404
    found = appointments.available_slots(doctor, day, clinic)
    return render(request, "portal/_slots.html", {"slots": found, "doctor": doctor, "clinic": clinic, "day": day})


@portal_required
def results(request):
    p = request.patient
    return render(
        request,
        "portal/results.html",
        {
            "lab": p.lab_orders.filter(status="verified").order_by("-created_at")[:30],
            "rad": p.rad_orders.filter(status="verified").select_related("exam").order_by("-created_at")[:30],
        },
    )


@portal_required
def lab_pdf(request, pk):
    from apps.laboratory.views import report_response

    order = get_object_or_404(request.patient.lab_orders, pk=pk, status="verified")
    return report_response(request, order)


@portal_required
def rad_pdf(request, pk):
    from apps.radiology.views import report_response

    order = get_object_or_404(request.patient.rad_orders, pk=pk, status="verified")
    return report_response(request, order)


@portal_required
def invoice_list(request):
    invoices = request.patient.invoices.filter(status__in=VISIBLE_INVOICES).order_by("-issued_at")
    return render(request, "portal/invoices.html", {"invoices": invoices[:50]})


@portal_required
def invoice_pdf(request, pk):
    from apps.billing.views import invoice_pdf_response

    inv = get_object_or_404(Invoice, pk=pk, patient=request.patient, status__in=VISIBLE_INVOICES)
    return invoice_pdf_response(request, inv)


@portal_required
def prescriptions(request):
    rx = (
        request.patient.prescriptions.exclude(status="cancelled")
        .select_related("visit__doctor")
        .prefetch_related("items__item")
    )
    return render(request, "portal/prescriptions.html", {"prescriptions": rx.order_by("-created_at")[:20]})
