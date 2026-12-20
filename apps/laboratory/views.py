from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.branching import default_branch
from apps.core.crud import Action, Column, Crud, Inline, badge
from apps.core.exports import pdf_response
from apps.core.qr import barcode_svg, qr_svg
from apps.emr.models import Visit
from apps.emr.services import is_treating_doctor
from apps.patients.models import Patient

from . import selectors, services
from .forms import LabOrderForm, LabPanelForm, LabTestForm, ReferenceRangeForm
from .models import LabOrder, LabOrderItem, LabPanel, LabTest, ReferenceRange


def _orders(request):
    return LabOrder.objects.for_branch(request.branch).select_related("patient", "doctor", "visit")


def _items_qs():
    return LabOrderItem.objects.select_related("test", "panel").order_by("test__category", "test__code")


class LabOrderCrud(Crud):
    model = LabOrder
    namespace = "laboratory"
    icon = "flask-conical"
    allow_create = allow_edit = allow_delete = False
    detail_template = "laboratory/order_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("created_at", _l("Ordered")),
        Column("patient", accessor=lambda o: o.patient.display_name, sortable=False),
        Column("doctor"),
        Column("priority"),
        Column("status"),
    ]
    search_fields = ["number", "patient__name_ar", "patient__mrn", "patient__mobile"]
    filters = ["status", "priority", "doctor"]
    date_filter = "created_at"
    select_related = ["patient", "doctor"]
    ordering = ["-created_at"]

    def render_cell(self, obj, col):
        if col.field == "status":
            return badge(obj.status, obj.get_status_display())
        if col.field == "priority":
            return (
                badge(obj.priority, obj.get_priority_display())
                if obj.priority != "routine"
                else obj.get_priority_display()
            )
        return super().render_cell(obj, col)

    def extra_detail_context(self, request, obj):
        items = list(_items_qs().filter(order=obj))
        return {
            "items": items,
            "can_result": request.user.has_perm("laboratory.change_laborder")
            and obj.status in ("received", "in_progress", "resulted"),
            "can_verify": request.user.has_perm("laboratory.approve_laborder") and obj.status == "resulted",
            "critical": [i for i in items if i.is_critical],
        }


class LabTestCrud(Crud):
    model = LabTest
    namespace = "laboratory"
    slug = "test"
    icon = "test-tube"
    form_class = LabTestForm
    columns = [
        Column("code", ltr=True, link=True),
        Column("name_ar"),
        Column("name_en"),
        Column("category"),
        Column("sample_type"),
        Column("unit", ltr=True),
        Column("price", num=True),
        Column("is_active"),
    ]
    search_fields = ["code", "name_ar", "name_en"]
    filters = ["category", "sample_type", "result_type", "is_active"]
    ordering = ["category", "code"]
    form_sections = [
        (_l("Test"), ["code", "name_ar", "name_en", "category", "sample_type", "unit", "price", "turnaround_hours"]),
        (_l("Result"), ["result_type", "decimals", "choices", "normal_choice", "is_active"]),
    ]
    inlines = [
        Inline(
            _l("Reference ranges"),
            "ranges",
            ["gender", "age_min_years", "age_max_years", "low", "high", "critical_low", "critical_high", "text"],
        )
    ]
    detail_actions = [
        Action(
            _l("Add reference range"), "laboratory:range_create_for", icon="plus", perm="laboratory.add_referencerange"
        )
    ]


class ReferenceRangeCrud(Crud):
    model = ReferenceRange
    namespace = "laboratory"
    slug = "range"
    form_class = ReferenceRangeForm
    columns = [
        Column("test", link=True),
        Column("gender"),
        Column("age_min_years", num=True),
        Column("age_max_years", num=True),
        Column("low", num=True),
        Column("high", num=True),
        Column("critical_low", num=True),
        Column("critical_high", num=True),
    ]
    search_fields = ["test__code", "test__name_ar"]
    filters = ["test", "gender"]
    select_related = ["test"]
    ordering = ["test__code", "gender", "age_min_years"]

    def success_url(self, obj):
        return reverse("laboratory:test_detail", args=[obj.test_id])


class LabPanelCrud(Crud):
    model = LabPanel
    namespace = "laboratory"
    slug = "panel"
    icon = "layers"
    form_class = LabPanelForm
    columns = [
        Column("code", ltr=True, link=True),
        Column("name_ar"),
        Column("name_en"),
        Column("tests", _l("Tests"), accessor=lambda p: p.tests.count(), num=True, sortable=False),
        Column("price", num=True),
        Column("is_active"),
    ]
    search_fields = ["code", "name_ar", "name_en"]
    filters = ["is_active"]
    inlines = [Inline(_l("Tests"), "tests", ["code", "name_ar", "unit", "price"])]


@login_required
@permission_required("laboratory.add_referencerange", raise_exception=True)
def range_create_for(request, pk):
    return redirect(f"{reverse('laboratory:range_create')}?test={pk}")


@login_required
@permission_required("laboratory.view_laborder", raise_exception=True)
def worklist(request):
    stage = request.GET.get("stage", "")
    priority = request.GET.get("priority", "")
    orders = selectors.worklist(request.branch, stage or None, priority or None)[:200]
    ctx = {
        "orders": orders,
        "stage": stage,
        "priority": priority,
        "counts": selectors.stage_counts(request.branch),
        "stages": [
            ("", _("All open")),
            ("collect", _("To collect")),
            ("receive", _("To receive")),
            ("results", _("Results")),
            ("verify", _("To verify")),
        ],
    }
    if request.headers.get("HX-Target") == "lab-worklist":
        return render(request, "laboratory/_worklist_table.html", ctx)
    return render(request, "laboratory/worklist.html", ctx)


def _catalogue():
    tests = LabTest.objects.filter(is_active=True).order_by("category", "code")
    groups = {}
    for t in tests:
        groups.setdefault(t.get_category_display(), []).append(t)
    panels = LabPanel.objects.filter(is_active=True).prefetch_related(
        Prefetch("tests", queryset=LabTest.objects.only("code"))
    )
    return groups, panels


@login_required
@permission_required("laboratory.add_laborder", raise_exception=True)
def order_new(request):
    patient = None
    if request.method == "POST":
        form = LabOrderForm(request.POST, request=request)
        if form.is_valid():
            d = form.cleaned_data
            try:
                order = services.create_lab_order(
                    patient=d["patient"],
                    user=request.user,
                    tests=d["tests"],
                    panels=d["panels"],
                    doctor=d["doctor"],
                    external_doctor=d["external_doctor"],
                    priority=d["priority"],
                    notes=d["notes"],
                    fasting=d["fasting"],
                    branch=default_branch(request),
                )
            except ValidationError as exc:
                form.add_error(None, exc.messages[0])
            else:
                messages.success(request, _("Order %(number)s created.") % {"number": order.number})
                return redirect("laboratory:laborder_detail", order.pk)
        patient = form.cleaned_data.get("patient") if hasattr(form, "cleaned_data") else None
    else:
        pid = request.GET.get("patient")
        patient = Patient.objects.filter(pk=pid).first() if pid and pid.isdigit() else None
        form = LabOrderForm(initial={"patient": patient}, request=request)
    groups, panels = _catalogue()
    return render(
        request, "laboratory/order_new.html", {"form": form, "patient": patient, "groups": groups, "panels": panels}
    )


@login_required
@permission_required("laboratory.view_laborder", raise_exception=True)
def visit_orders(request, pk):
    """Orders panel inside the visit workspace: lab and imaging requested during this visit."""
    visit = get_object_or_404(Visit.objects.for_branch(request.branch).select_related("patient", "doctor"), pk=pk)
    can_order = not visit.is_locked and is_treating_doctor(request.user, visit)
    if request.method == "POST":
        if not can_order:
            raise PermissionDenied
        kind = request.POST.get("kind")
        try:
            if kind == "lab" and request.user.has_perm("laboratory.add_laborder"):
                tests = LabTest.objects.filter(pk__in=request.POST.getlist("tests"), is_active=True)
                panels = LabPanel.objects.filter(pk__in=request.POST.getlist("panels"), is_active=True)
                order = services.create_lab_order(
                    patient=visit.patient,
                    user=request.user,
                    tests=tests,
                    panels=panels,
                    visit=visit,
                    priority=request.POST.get("priority", "routine"),
                    notes=request.POST.get("notes", ""),
                    fasting=request.POST.get("fasting") == "on",
                )
                messages.success(request, _("Lab order %(number)s sent.") % {"number": order.number})
            elif kind == "rad" and request.user.has_perm("radiology.add_radorder"):
                from apps.radiology.models import RadExam
                from apps.radiology.services import create_rad_orders

                exams = RadExam.objects.filter(pk__in=request.POST.getlist("exams"), is_active=True)
                create_rad_orders(
                    patient=visit.patient,
                    user=request.user,
                    exams=exams,
                    visit=visit,
                    priority=request.POST.get("priority", "routine"),
                    clinical_info=request.POST.get("notes", ""),
                )
                messages.success(request, _("Imaging request sent."))
            else:
                raise PermissionDenied
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
    ctx = {
        "visit": visit,
        "can_order": can_order,
        "lab_orders": visit.lab_orders.prefetch_related(Prefetch("items", queryset=_items_qs())),
        "priorities": LabOrder.PRIORITY,
    }
    if can_order:
        ctx["groups"], ctx["panels"] = _catalogue()
    try:
        from apps.radiology.models import RadExam

        ctx["rad_orders"] = visit.rad_orders.select_related("exam")
        if can_order:
            ctx["exams"] = RadExam.objects.filter(is_active=True).order_by("modality", "code")
    except (ImportError, AttributeError):
        pass
    return render(request, "laboratory/_visit_orders.html", ctx)


@login_required
@permission_required("laboratory.view_laborder", raise_exception=True)
def patient_recent(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    return render(
        request,
        "laboratory/_patient_recent.html",
        {"patient": patient, "results": selectors.patient_recent_results(patient)},
    )


@login_required
@require_POST
def action(request, pk, name):
    order = get_object_or_404(_orders(request), pk=pk)
    perms = {
        "collect": "laboratory.change_laborder",
        "receive": "laboratory.change_laborder",
        "verify": "laboratory.approve_laborder",
        "reopen": "laboratory.approve_laborder",
        "cancel": "laboratory.change_laborder",
    }
    if name not in perms:
        raise PermissionDenied
    if not request.user.has_perm(perms[name]):
        raise PermissionDenied
    try:
        if name in ("collect", "receive"):
            services.advance(order, request.user, name)
            messages.success(request, _("Updated."))
        elif name == "verify":
            services.verify_order(order, request.user)
            messages.success(request, _("Results verified and released."))
        elif name == "reopen":
            services.unverify_order(order, request.user, request.POST.get("reason", ""))
            messages.warning(request, _("Report reopened for correction."))
        elif name == "cancel":
            services.cancel_order(order, request.user, request.POST.get("reason", ""))
            messages.success(request, _("Order cancelled."))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect(request.POST.get("next") or reverse("laboratory:laborder_detail", args=[order.pk]))


@login_required
@permission_required("laboratory.change_laborder", raise_exception=True)
@require_POST
def results(request, pk):
    order = get_object_or_404(_orders(request), pk=pk)
    values, comments = {}, {}
    for key, val in request.POST.items():
        if key.startswith("r_") and key[2:].isdigit():
            values[int(key[2:])] = val
        elif key.startswith("c_") and key[2:].isdigit():
            comments[int(key[2:])] = val
    try:
        services.enter_results(order, request.user, values, comments)
        order.refresh_from_db()
        if order.status == "resulted":
            messages.success(request, _("All results saved. Ready for verification."))
        else:
            messages.success(request, _("Results saved."))
    except ValidationError as exc:
        for m in exc.messages:
            messages.error(request, m)
    return redirect("laboratory:laborder_detail", order.pk)


@login_required
@permission_required("laboratory.print_laborder", raise_exception=True)
def labels(request, pk):
    order = get_object_or_404(_orders(request), pk=pk)
    samples = {}
    for item in order.items.select_related("test").exclude(status="cancelled"):
        samples.setdefault(item.test.get_sample_type_display(), []).append(item.test.code)
    return pdf_response(
        f"{order.number}-labels",
        "laboratory/pdf/labels.html",
        {"order": order, "samples": samples, "barcode": barcode_svg(order.number)},
        request,
    )


@login_required
@permission_required("laboratory.print_laborder", raise_exception=True)
def report_pdf(request, pk):
    order = get_object_or_404(_orders(request), pk=pk)
    if order.status != "verified" and not request.user.has_perm("laboratory.approve_laborder"):
        raise PermissionDenied
    return report_response(request, order)


def report_response(request, order):
    """Shared with the patient portal."""
    verify_url = request.build_absolute_uri(reverse("laboratory:verify", args=[services.verification_token(order)]))
    return pdf_response(
        order.number,
        "laboratory/pdf/report.html",
        {
            "order": order,
            "items": _items_qs().filter(order=order).exclude(status="cancelled"),
            "qr": qr_svg(verify_url, box_size=3),
            "verify_url": verify_url,
        },
        request,
    )


def verify_public(request, token):
    """Public page linked from the report QR: confirms the report is genuine without exposing results."""
    order = services.order_from_token(token)
    return render(request, "laboratory/verify.html", {"order": order}, status=200 if order else 404)


@login_required
@permission_required("laboratory.view_laborder", raise_exception=True)
def home(request):
    return redirect("laboratory:worklist")
