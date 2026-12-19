import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.crud import Column, Crud
from apps.core.exports import pdf_response
from apps.core.qr import qr_svg
from apps.inventory.models import Item

from . import services
from .forms import NotesForm, NoteTemplateForm, ReferralForm, VitalsForm
from .models import Diagnosis, ICD10Code, NoteTemplate, Prescription, PrescriptionItem, Referral, Visit
from .selectors import last_vitals, search_icd10


def _visit_qs(request):
    return Visit.objects.for_branch(request.branch).select_related("patient", "doctor", "clinic")


class VisitCrud(Crud):
    model = Visit
    namespace = "emr"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("number", ltr=True, link=True),
        Column("started_at"),
        Column("patient", accessor=lambda v: v.patient.display_name, sortable=False),
        Column("doctor"),
        Column("clinic"),
        Column("chief_complaint", sortable=False),
        Column("status", badge=True),
    ]
    search_fields = ["number", "patient__name_ar", "patient__mrn", "chief_complaint"]
    filters = ["status", "doctor", "clinic"]
    date_filter = "started_at"
    select_related = ["patient", "doctor", "clinic"]
    ordering = ["-started_at"]

    def render_cell(self, obj, col):
        if col.field == "status":
            from apps.core.crud import badge

            return badge("signed" if obj.status == "signed" else "open", obj.get_status_display())
        return super().render_cell(obj, col)

    def detail_view(self, request, pk):
        return redirect("emr:visit_workspace", pk)

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.GET.get("mine") and hasattr(request.user, "employee"):
            qs = qs.filter(doctor=request.user.employee)
        return qs


class PrescriptionCrud(Crud):
    model = Prescription
    namespace = "emr"
    allow_create = allow_edit = allow_delete = False
    detail_template = "emr/prescription_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("created_at", _l("Date")),
        Column("patient", accessor=lambda r: r.patient.display_name, sortable=False),
        Column("doctor"),
        Column("status", badge=True),
    ]
    search_fields = ["number", "patient__name_ar", "patient__mrn"]
    filters = ["status", "doctor"]
    date_filter = "created_at"
    select_related = ["patient", "doctor"]
    ordering = ["-created_at"]

    def render_cell(self, obj, col):
        if col.field == "status":
            from apps.core.crud import badge

            return badge(obj.status, obj.get_status_display())
        return super().render_cell(obj, col)


class NoteTemplateCrud(Crud):
    model = NoteTemplate
    namespace = "emr"
    slug = "notetemplate"
    form_class = NoteTemplateForm
    columns = [Column("name", link=True), Column("specialty"), Column("is_active")]
    filters = ["specialty", "is_active"]
    search_fields = ["name"]
    select_related = ["specialty"]
    ordering = ["specialty__name_ar", "name"]


class ICD10Crud(Crud):
    model = ICD10Code
    namespace = "emr"
    slug = "icd10"
    fields = ["code", "title_en", "title_ar", "chapter"]
    columns = [Column("code", ltr=True, link=True), Column("title_ar"), Column("title_en")]
    search_fields = ["code", "title_en", "title_ar"]
    ordering = ["code"]
    allow_delete = False

    def get_queryset(self, request):
        return ICD10Code.objects.all()


class ReferralCrud(Crud):
    model = Referral
    namespace = "emr"
    allow_create = False
    fields = ["status"]
    columns = [
        Column("created_at", _l("Date")),
        Column("patient", accessor=lambda r: r.patient.display_name, sortable=False),
        Column("to_clinic"),
        Column("to_doctor"),
        Column("urgency"),
        Column("status", badge=True),
    ]
    filters = ["status", "urgency", "to_clinic"]
    select_related = ["patient", "to_clinic", "to_doctor"]
    ordering = ["-created_at"]


def _workspace_ctx(request, visit, **extra):
    user = request.user
    patient = visit.patient
    ctx = {
        "visit": visit,
        "object": visit,
        "patient": patient,
        "can_notes": services.can_edit_notes(user, visit),
        "can_vitals": services.can_edit_vitals(user, visit),
        "is_doctor": services.is_treating_doctor(user, visit),
        "notes_form": NotesForm(instance=visit, request=request),
        "vitals_form": VitalsForm(instance=visit, request=request),
        "referral_form": ReferralForm(request=request),
        "diagnoses": visit.diagnoses.select_related("code"),
        "prescriptions": visit.prescriptions.prefetch_related("items__item"),
        "templates": NoteTemplate.objects.filter(is_active=True, specialty_id=visit.clinic.specialty_id),
        "allergies": patient.allergies.all(),
        "previous": last_vitals(patient) if not visit.bp_systolic else None,
        "history": patient.visits.exclude(pk=visit.pk).select_related("doctor").prefetch_related("diagnoses__code")[:5],
        "addenda": visit.addenda.select_related("author"),
        "referrals": visit.referrals.select_related("to_clinic", "to_doctor"),
        "frequencies": PrescriptionItem.FREQUENCIES,
        "routes": PrescriptionItem.ROUTES,
    }
    try:
        ctx["orders_url"] = reverse("laboratory:visit_orders", args=[visit.pk])
    except NoReverseMatch:
        ctx["orders_url"] = None
    ctx.update(extra)
    return ctx


@login_required
@permission_required("emr.view_visit", raise_exception=True)
def workspace(request, pk):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    return render(request, "emr/workspace.html", _workspace_ctx(request, visit))


@login_required
@require_POST
def save_section(request, pk, section):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    form_cls = {"notes": NotesForm, "vitals": VitalsForm}.get(section)
    if form_cls is None:
        raise PermissionDenied
    form = form_cls(request.POST, instance=Visit.objects.get(pk=pk), request=request)
    if form.is_valid():
        try:
            services.update_visit(visit, request.user, form.cleaned_data)
            messages.success(request, _("Saved."))
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        form = form_cls(instance=visit, request=request)
    else:
        messages.error(request, _("Check the highlighted fields."))
    template = "emr/_notes.html" if section == "notes" else "emr/_vitals.html"
    return render(request, template, _workspace_ctx(request, visit, **{f"{section}_form": form}))


@login_required
@permission_required("emr.view_visit", raise_exception=True)
def icd_search(request, pk):
    return render(request, "emr/_icd_results.html", {"results": search_icd10(request.GET.get("q")), "visit_id": pk})


@login_required
@require_POST
def add_dx(request, pk):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    code = get_object_or_404(ICD10Code, pk=request.POST.get("code"))
    services.add_diagnosis(visit, request.user, code, primary=request.POST.get("primary") == "1")
    return render(request, "emr/_diagnoses.html", _workspace_ctx(request, visit))


@login_required
@require_POST
def remove_dx(request, pk):
    dx = get_object_or_404(Diagnosis.objects.select_related("visit"), pk=pk)
    services.remove_diagnosis(dx, request.user)
    return render(request, "emr/_diagnoses.html", _workspace_ctx(request, dx.visit))


@login_required
@require_POST
def use_template(request, pk):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    services.apply_template(visit, request.user, get_object_or_404(NoteTemplate, pk=request.POST.get("template")))
    messages.success(request, _("Template applied to empty sections."))
    return redirect("emr:visit_workspace", pk)


@login_required
@require_POST
def sign(request, pk):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    try:
        services.sign_visit(visit, request.user)
        messages.success(request, _("Visit signed and locked."))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect("emr:visit_workspace", pk)


@login_required
@require_POST
def addendum(request, pk):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    try:
        services.add_addendum(visit, request.user, request.POST.get("text", ""))
        messages.success(request, _("Addendum added."))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect("emr:visit_workspace", pk)


@login_required
@require_POST
def refer(request, pk):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    form = ReferralForm(request.POST, request=request)
    if form.is_valid():
        d = form.cleaned_data
        services.create_referral(visit, request.user, d["to_clinic"], d["reason"], d["to_doctor"], d["urgency"])
        messages.success(request, _("Referral created."))
    else:
        messages.error(request, _("Choose a clinic and write the reason."))
    return redirect("emr:visit_workspace", pk)


@login_required
@permission_required("emr.view_prescription", raise_exception=True)
def drug_search(request):
    q = request.GET.get("q", "").strip()
    items = []
    if len(q) >= 2:
        qs = Item.objects.filter(is_drug=True, is_active=True).filter(
            Q(name_ar__icontains=q) | Q(name_en__icontains=q) | Q(generic_name__icontains=q) | Q(sku__iexact=q)
        )
        stock = Q(batches__warehouse__kind="pharmacy")
        if request.branch is not None:
            stock &= Q(batches__warehouse__branch=request.branch)
        items = qs.annotate(stock=Sum("batches__quantity", filter=stock)).order_by("name_ar")[:12]
    return render(request, "emr/_drug_results.html", {"items": items})


@login_required
@require_POST
def prescribe(request, pk):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    try:
        raw = json.loads(request.POST.get("lines") or "[]")
    except ValueError:
        raw = []
    raw = [r for r in raw if isinstance(r, dict) and str(r.get("item", "")).isdigit()] if isinstance(raw, list) else []
    items = {i.pk: i for i in Item.objects.filter(pk__in=[r.get("item") for r in raw], is_drug=True)}
    lines = []
    for r in raw:
        item = items.get(int(r.get("item") or 0))
        if not item:
            continue
        try:
            qty = Decimal(str(r.get("quantity"))) if r.get("quantity") not in (None, "") else None
            days = int(r.get("duration_days") or 5)
        except (InvalidOperation, ValueError):
            qty, days = None, 5
        lines.append(
            {
                "item": item,
                "dose": r.get("dose", "")[:60],
                "frequency": r.get("frequency", "bid"),
                "route": r.get("route", "oral"),
                "duration_days": days,
                "quantity": qty,
                "instructions": r.get("instructions", "")[:255],
            }
        )
    try:
        _rx, warnings = services.create_prescription(
            visit, request.user, lines, request.POST.get("notes", ""), request.POST.get("override_reason", "")
        )
        messages.success(request, _("Prescription saved and sent to the pharmacy."))
        return render(
            request, "emr/_prescriptions.html", _workspace_ctx(request, visit, rx_saved=True, rx_warnings=warnings)
        )
    except services.PrescriptionBlocked as exc:
        return render(
            request,
            "emr/_prescriptions.html",
            _workspace_ctx(
                request,
                visit,
                rx_warnings=exc.warnings,
                rx_blocked=True,
                rx_lines=raw,
                rx_notes=request.POST.get("notes"),
            ),
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return render(request, "emr/_prescriptions.html", _workspace_ctx(request, visit, rx_lines=raw))


@login_required
@require_POST
def check_safety(request, pk):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    ids = [int(i) for i in request.POST.getlist("item") if i.isdigit()]
    warnings = services.check_prescription_safety(visit.patient, list(Item.objects.filter(pk__in=ids)))
    return render(request, "emr/_warnings.html", {"rx_warnings": warnings})


@login_required
@require_POST
def cancel_rx(request, pk):
    rx = get_object_or_404(Prescription, pk=pk)
    try:
        services.cancel_prescription(rx, request.user)
        messages.success(request, _("Prescription cancelled."))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect("emr:visit_workspace", rx.visit_id)


@login_required
@permission_required("emr.print_prescription", raise_exception=True)
def prescription_pdf(request, pk):
    rx = get_object_or_404(Prescription.objects.select_related("patient", "doctor", "visit"), pk=pk)
    return pdf_response(
        rx.number,
        "emr/pdf/prescription.html",
        {"rx": rx, "items": rx.items.select_related("item"), "qr": qr_svg(rx.number, box_size=3)},
        request,
    )


@login_required
@permission_required("emr.print_visit", raise_exception=True)
def visit_pdf(request, pk):
    visit = get_object_or_404(_visit_qs(request), pk=pk)
    return pdf_response(
        visit.number,
        "emr/pdf/visit.html",
        {
            "visit": visit,
            "diagnoses": visit.diagnoses.select_related("code"),
            "addenda": visit.addenda.all(),
            "prescriptions": visit.prescriptions.prefetch_related("items__item"),
        },
        request,
    )
