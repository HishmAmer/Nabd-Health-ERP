import datetime as dt

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.crud import Column, Crud
from apps.core.models import Branch, Clinic
from apps.hr.models import Doctor
from apps.patients.models import Patient

from . import services
from .forms import BookingForm, LeaveForm, ScheduleForm, WalkInForm
from .models import Appointment, DoctorLeave, DoctorSchedule
from .selectors import calendar_events, today_queue, waiting_board

STATUS_COLORS = {
    "booked": "info",
    "confirmed": "primary",
    "arrived": "warning",
    "in_consultation": "warning",
    "finished": "success",
    "no_show": "danger",
    "cancelled": "danger",
}


def _branch_doctors(request):
    return Doctor.objects.for_branch(request.branch).filter(status="active").select_related("specialty")


class AppointmentCrud(Crud):
    model = Appointment
    namespace = "appointments"
    allow_create = False
    allow_edit = False
    detail_template = "appointments/appointment_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("start", _l("Time")),
        Column("patient", accessor=lambda a: a.patient.display_name, sortable=False),
        Column("doctor"),
        Column("clinic"),
        Column("get_kind_display", _l("Type"), sortable=False),
        Column("status", badge=True, accessor=None),
        Column("queue_number", num=True),
    ]
    search_fields = ["number", "patient__name_ar", "patient__mrn", "patient__mobile"]
    filters = ["status", "doctor", "clinic", "kind", "source"]
    date_filter = "start"
    select_related = ["patient", "doctor", "clinic"]
    ordering = ["-start"]

    def render_cell(self, obj, col):
        if col.field == "status":
            from apps.core.crud import badge

            return badge(obj.status, obj.get_status_display())
        return super().render_cell(obj, col)


class ScheduleCrud(Crud):
    model = DoctorSchedule
    namespace = "appointments"
    slug = "schedule"
    form_class = ScheduleForm
    columns = [
        Column("doctor", link=True),
        Column("clinic"),
        Column("weekday"),
        Column("start_time"),
        Column("end_time"),
        Column("slot_minutes", num=True),
        Column("is_active"),
    ]
    filters = ["doctor", "clinic", "weekday", "is_active"]
    select_related = ["doctor", "clinic"]
    ordering = ["doctor__name_ar", "weekday", "start_time"]


class LeaveCrud(Crud):
    model = DoctorLeave
    namespace = "appointments"
    slug = "leave"
    form_class = LeaveForm
    columns = [Column("doctor", link=True), Column("date_from"), Column("date_to"), Column("reason")]
    filters = ["doctor"]
    select_related = ["doctor"]
    ordering = ["-date_from"]

    def get_queryset(self, request):
        return DoctorLeave.objects.filter(doctor__in=_branch_doctors(request)).select_related("doctor")


@login_required
@permission_required("appointments.view_appointment", raise_exception=True)
def calendar(request):
    return render(
        request,
        "appointments/calendar.html",
        {
            "doctors": _branch_doctors(request),
            "clinics": Clinic.objects.for_branch(request.branch).filter(is_active=True),
        },
    )


@login_required
@permission_required("appointments.view_appointment", raise_exception=True)
def events(request):
    start = parse_datetime(request.GET.get("start", "")) or timezone.now() - dt.timedelta(days=7)
    end = parse_datetime(request.GET.get("end", "")) or timezone.now() + dt.timedelta(days=7)
    data = []
    for a in calendar_events(start, end, request.branch, request.GET.get("doctor"), request.GET.get("clinic")):
        data.append(
            {
                "id": a.pk,
                "title": f"{a.patient.display_name}",
                "start": a.start.isoformat(),
                "end": a.end.isoformat(),
                "classNames": [f"ev-{STATUS_COLORS.get(a.status, 'info')}"],
                "editable": a.status in ("booked", "confirmed") and a.kind == "scheduled",
                "extendedProps": {
                    "doctor": str(a.doctor),
                    "clinic": str(a.clinic),
                    "status": a.get_status_display(),
                    "number": a.number,
                    "url": f"/appointments/appointment/{a.pk}/",
                },
            }
        )
    return JsonResponse(data, safe=False)


@login_required
@permission_required("appointments.change_appointment", raise_exception=True)
@require_POST
def move(request, pk):
    appt = get_object_or_404(Appointment.objects.for_branch(request.branch), pk=pk)
    start, end = parse_datetime(request.POST.get("start", "")), parse_datetime(request.POST.get("end", ""))
    if not start:
        return JsonResponse({"ok": False, "error": _("Invalid time.")}, status=400)
    try:
        services.reschedule(appt, start, end)
    except ValidationError as exc:
        return JsonResponse({"ok": False, "error": exc.messages[0]}, status=400)
    return JsonResponse({"ok": True, "message": _("Appointment moved.")})


@login_required
@permission_required("appointments.add_appointment", raise_exception=True)
def book(request):
    form = BookingForm(
        request.POST or None,
        request=request,
        initial={
            "patient": request.GET.get("patient"),
            "doctor": request.GET.get("doctor"),
            "clinic": request.GET.get("clinic"),
            "date": request.GET.get("date") or timezone.localdate(),
        },
    )
    form.fields["doctor"].queryset = _branch_doctors(request)
    patient = None
    pid = request.POST.get("patient") or request.GET.get("patient")
    if pid:
        patient = Patient.objects.filter(pk=pid).first()
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            appt = services.book_appointment(
                patient=d["patient"],
                doctor=d["doctor"],
                clinic=d["clinic"],
                start=d["slot"],
                branch=d["clinic"].branch,
                source=d["source"],
                notes=d["notes"],
                is_follow_up=d["is_follow_up"],
            )
            messages.success(request, _("Appointment %(n)s booked.") % {"n": appt.number})
            return redirect("appointments:appointment_detail", appt.pk)
        except ValidationError as exc:
            form.add_error(None, exc.messages[0])
    return render(request, "appointments/book.html", {"form": form, "patient": patient})


@login_required
@permission_required("appointments.view_appointment", raise_exception=True)
def slots(request):
    doctor = Doctor.objects.filter(pk=request.GET.get("doctor") or 0).first()
    clinic = Clinic.objects.filter(pk=request.GET.get("clinic") or 0).first()
    try:
        day = dt.date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        day = timezone.localdate()
    items = services.available_slots(doctor, day, clinic) if doctor else []
    return render(request, "appointments/_slots.html", {"slots": items, "doctor": doctor, "day": day})


@login_required
@permission_required("appointments.view_appointment", raise_exception=True)
def doctor_clinics(request):
    doctor = Doctor.objects.filter(pk=request.GET.get("doctor") or 0).first()
    clinics = Clinic.objects.filter(schedules__doctor=doctor).distinct() if doctor else Clinic.objects.none()
    return render(request, "appointments/_clinic_options.html", {"clinics": clinics, "doctor": doctor})


ACTIONS = {
    "confirm": (services.confirm, "appointments.change_appointment", _l("Appointment confirmed.")),
    "check_in": (services.check_in, "appointments.change_appointment", _l("Patient checked in.")),
    "call": (services.call_patient, "appointments.change_appointment", _l("Patient called.")),
    "finish": (services.finish, "appointments.change_appointment", _l("Visit finished.")),
    "no_show": (services.mark_no_show, "appointments.change_appointment", _l("Marked as no-show.")),
}


@login_required
@require_POST
def action(request, pk, name):
    appt = get_object_or_404(Appointment.objects.for_branch(request.branch), pk=pk)
    if name == "cancel":
        handler, perm, msg = (
            (lambda a: services.cancel(a, request.POST.get("reason", ""))),
            "appointments.change_appointment",
            _("Appointment cancelled."),
        )
    elif name == "start":
        if not request.user.has_perm("emr.add_visit"):
            raise Http404
        try:
            visit = services.start_consultation(appt)
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
            return redirect(request.POST.get("next") or "appointments:appointment_detail", pk)
        return redirect("emr:visit_workspace", visit.pk)
    elif name in ACTIONS:
        handler, perm, msg = ACTIONS[name]
    else:
        raise Http404
    if not request.user.has_perm(perm):
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied
    try:
        handler(appt)
        messages.success(request, str(msg))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    nxt = request.POST.get("next")
    if request.htmx and nxt == "queue":
        return queue_board(request)
    return redirect(nxt if nxt and nxt.startswith("/") else f"/appointments/appointment/{pk}/")


@login_required
@permission_required("appointments.view_appointment", raise_exception=True)
def queue(request):
    form = WalkInForm(request.POST or None, request=request)
    form.fields["doctor"].queryset = _branch_doctors(request)
    if request.method == "POST":
        if not request.user.has_perm("appointments.add_appointment"):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        if form.is_valid():
            d = form.cleaned_data
            appt = services.register_walk_in(
                patient=d["patient"],
                doctor=d["doctor"],
                clinic=d["clinic"],
                branch=d["clinic"].branch,
                notes=d["notes"],
            )
            messages.success(request, _("Walk-in added with number %(n)s.") % {"n": appt.queue_number})
            return redirect("appointments:queue")
    branch = request.branch or request.user.branch
    return render(request, "appointments/queue.html", {"form": form, "branch": branch, **_queue_ctx(request)})


def _queue_ctx(request):
    qs = today_queue(request.branch, clinic=request.GET.get("clinic") or None)
    clinics = {}
    for a in qs.order_by("queue_number", "start"):
        clinics.setdefault(a.clinic, {"expected": [], "waiting": [], "inside": [], "done": 0})
        bucket = clinics[a.clinic]
        if a.status in ("booked", "confirmed"):
            bucket["expected"].append(a)
        elif a.status == "arrived":
            bucket["waiting"].append(a)
        elif a.status == "in_consultation":
            bucket["inside"].append(a)
        elif a.status == "finished":
            bucket["done"] += 1
    return {"clinics": clinics}


@login_required
@permission_required("appointments.view_appointment", raise_exception=True)
def queue_board(request):
    return render(request, "appointments/_queue_board.html", _queue_ctx(request))


def queue_display(request, branch_code):
    """Waiting-room TV screen. Public on purpose: it shows ticket numbers and clinics only, no names."""
    branch = get_object_or_404(Branch, code=branch_code, is_active=True)
    board = waiting_board(branch)
    template = "appointments/_display_board.html" if request.htmx else "appointments/display.html"
    return render(request, template, {"branch": branch, **board})
