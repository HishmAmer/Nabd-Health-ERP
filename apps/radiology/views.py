from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_datetime
from django.utils.timezone import make_aware
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.branching import default_branch
from apps.core.crud import Column, Crud, badge
from apps.core.exports import pdf_response
from apps.core.forms import StyledForm, StyledModelForm
from apps.core.qr import qr_svg
from apps.hr.models import Doctor
from apps.patients.models import Patient

from . import selectors, services
from .models import MODALITIES, RadExam, RadImage, RadOrder, ReportTemplate


def _orders(request):
    return RadOrder.objects.for_branch(request.branch).select_related("patient", "exam", "doctor", "visit")


class RadExamForm(StyledModelForm):
    class Meta:
        model = RadExam
        fields = [
            "code",
            "name_ar",
            "name_en",
            "modality",
            "body_part",
            "price",
            "duration_minutes",
            "contrast",
            "preparation",
            "is_active",
        ]


class ReportTemplateForm(StyledModelForm):
    class Meta:
        model = ReportTemplate
        fields = ["name", "modality", "exam", "findings", "impression", "is_active"]
        widgets = {"findings": forms.Textarea(attrs={"rows": 8}), "impression": forms.Textarea(attrs={"rows": 3})}


class RadOrderForm(StyledForm):
    patient = forms.ModelChoiceField(label=_l("Patient"), queryset=Patient.objects.all(), widget=forms.HiddenInput)
    exams = forms.ModelMultipleChoiceField(
        label=_l("Exams"), queryset=RadExam.objects.filter(is_active=True), widget=forms.CheckboxSelectMultiple
    )
    doctor = forms.ModelChoiceField(
        label=_l("Ordering doctor"), queryset=Doctor.objects.filter(status="active"), required=False
    )
    priority = forms.ChoiceField(label=_l("Priority"), choices=RadOrder.PRIORITY, initial="routine")
    clinical_info = forms.CharField(
        label=_l("Clinical information"), required=False, widget=forms.Textarea(attrs={"rows": 2})
    )


class RadOrderCrud(Crud):
    model = RadOrder
    namespace = "radiology"
    icon = "scan-line"
    allow_create = allow_edit = allow_delete = False
    detail_template = "radiology/order_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("created_at", _l("Ordered")),
        Column("patient", accessor=lambda o: o.patient.display_name, sortable=False),
        Column("exam"),
        Column("scheduled_at"),
        Column("priority"),
        Column("status"),
    ]
    search_fields = ["number", "patient__name_ar", "patient__mrn", "exam__name_ar", "exam__code"]
    filters = ["status", "priority", "exam__modality", "doctor"]
    date_filter = "created_at"
    select_related = ["patient", "exam", "doctor"]
    ordering = ["-created_at"]

    def render_cell(self, obj, col):
        if col.field in ("status", "priority"):
            value = getattr(obj, col.field)
            label = getattr(obj, f"get_{col.field}_display")()
            return badge(value, label) if value != "routine" else label
        return super().render_cell(obj, col)

    def extra_detail_context(self, request, obj):
        user = request.user
        templates = ReportTemplate.objects.filter(is_active=True).filter(models_q_for_exam(obj.exam)).order_by("name")
        return {
            "images": obj.images.all(),
            "templates": templates,
            "can_work": user.has_perm("radiology.change_radorder"),
            "can_verify": user.has_perm("radiology.approve_radorder") and obj.status == "reported",
        }


def models_q_for_exam(exam):
    from django.db.models import Q

    return Q(exam=exam) | Q(exam__isnull=True, modality=exam.modality) | Q(exam__isnull=True, modality="")


class RadExamCrud(Crud):
    model = RadExam
    namespace = "radiology"
    slug = "exam"
    form_class = RadExamForm
    columns = [
        Column("code", ltr=True, link=True),
        Column("name_ar"),
        Column("modality"),
        Column("body_part"),
        Column("price", num=True),
        Column("duration_minutes", num=True),
        Column("is_active"),
    ]
    search_fields = ["code", "name_ar", "name_en", "body_part"]
    filters = ["modality", "contrast", "is_active"]
    ordering = ["modality", "code"]


class ReportTemplateCrud(Crud):
    model = ReportTemplate
    namespace = "radiology"
    slug = "template"
    form_class = ReportTemplateForm
    columns = [Column("name", link=True), Column("modality"), Column("exam"), Column("is_active")]
    search_fields = ["name", "findings"]
    filters = ["modality", "is_active"]
    select_related = ["exam"]


@login_required
@permission_required("radiology.view_radorder", raise_exception=True)
def worklist(request):
    stage = request.GET.get("stage", "")
    modality = request.GET.get("modality", "")
    ctx = {
        "orders": selectors.worklist(request.branch, stage or None, modality or None)[:200],
        "stage": stage,
        "modality": modality,
        "modalities": MODALITIES,
        "counts": selectors.stage_counts(request.branch),
        "today": selectors.todays_schedule(request.branch),
        "stages": [
            ("", _("All open")),
            ("schedule", _("To schedule")),
            ("perform", _("Scheduled")),
            ("report", _("To report")),
            ("verify", _("To verify")),
        ],
    }
    if request.headers.get("HX-Target") == "rad-worklist":
        return render(request, "radiology/_worklist_table.html", ctx)
    return render(request, "radiology/worklist.html", ctx)


@login_required
@permission_required("radiology.add_radorder", raise_exception=True)
def order_new(request):
    patient = None
    if request.method == "POST":
        form = RadOrderForm(request.POST, request=request)
        if form.is_valid():
            d = form.cleaned_data
            try:
                orders = services.create_rad_orders(
                    patient=d["patient"],
                    user=request.user,
                    exams=d["exams"],
                    doctor=d["doctor"],
                    priority=d["priority"],
                    clinical_info=d["clinical_info"],
                    branch=default_branch(request),
                )
            except ValidationError as exc:
                form.add_error(None, exc.messages[0])
            else:
                messages.success(request, _("%(count)s imaging order(s) created.") % {"count": len(orders)})
                return redirect("radiology:radorder_detail", orders[0].pk)
        patient = form.cleaned_data.get("patient") if hasattr(form, "cleaned_data") else None
    else:
        pid = request.GET.get("patient")
        patient = Patient.objects.filter(pk=pid).first() if pid and pid.isdigit() else None
        form = RadOrderForm(initial={"patient": patient}, request=request)
    exams = RadExam.objects.filter(is_active=True).order_by("modality", "code")
    return render(request, "radiology/order_new.html", {"form": form, "patient": patient, "exams": exams})


@login_required
@require_POST
def action(request, pk, name):
    order = get_object_or_404(_orders(request), pk=pk)
    perm = "radiology.approve_radorder" if name == "verify" else "radiology.change_radorder"
    if name not in {"schedule", "perform", "report", "verify", "cancel"} or not request.user.has_perm(perm):
        raise PermissionDenied
    try:
        if name == "schedule":
            when = parse_datetime(request.POST.get("scheduled_at", ""))
            services.schedule(order, request.user, make_aware(when) if when and when.tzinfo is None else when)
            messages.success(request, _("Exam scheduled."))
        elif name == "perform":
            services.mark_performed(order, request.user, request.POST.get("study_uid", ""))
            messages.success(request, _("Marked as performed."))
        elif name == "report":
            services.save_report(
                order, request.user, request.POST.get("findings", ""), request.POST.get("impression", "")
            )
            messages.success(request, _("Report saved."))
        elif name == "verify":
            services.verify_report(order, request.user)
            messages.success(request, _("Report verified and released."))
        elif name == "cancel":
            services.cancel_order(order, request.user, request.POST.get("reason", ""))
            messages.success(request, _("Order cancelled."))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect(request.POST.get("next") or reverse("radiology:radorder_detail", args=[order.pk]))


@login_required
@permission_required("radiology.change_radorder", raise_exception=True)
@require_POST
def upload_image(request, pk):
    order = get_object_or_404(_orders(request), pk=pk)
    files = request.FILES.getlist("files")
    if not files:
        messages.error(request, _("Choose at least one file."))
    for f in files:
        try:
            services.add_image(order, request.user, f, request.POST.get("caption", ""))
        except ValidationError as exc:
            messages.error(request, f"{f.name}: {exc.messages[0]}")
    return redirect("radiology:radorder_detail", order.pk)


@login_required
@permission_required("radiology.view_radorder", raise_exception=True)
def image_file(request, pk):
    image = get_object_or_404(RadImage.objects.select_related("order"), pk=pk)
    if not _orders(request).filter(pk=image.order_id).exists():
        raise Http404
    return FileResponse(image.file.open("rb"), as_attachment=not image.is_image)


@login_required
@permission_required("radiology.change_radorder", raise_exception=True)
@require_POST
def delete_image(request, pk):
    image = get_object_or_404(RadImage.objects.select_related("order"), pk=pk)
    if not _orders(request).filter(pk=image.order_id).exists() or image.order.status == "verified":
        raise PermissionDenied
    order_id = image.order_id
    image.file.delete(save=False)
    image.delete()
    return redirect("radiology:radorder_detail", order_id)


@login_required
@permission_required("radiology.print_radorder", raise_exception=True)
def report_pdf(request, pk):
    order = get_object_or_404(_orders(request), pk=pk)
    if order.status not in ("reported", "verified"):
        raise Http404
    return report_response(request, order)


def report_response(request, order):
    """Shared with the patient portal."""
    verify_url = request.build_absolute_uri(reverse("radiology:verify", args=[services.verification_token(order)]))
    return pdf_response(
        order.number,
        "radiology/pdf/report.html",
        {"order": order, "qr": qr_svg(verify_url, box_size=3), "verify_url": verify_url},
        request,
    )


def verify_public(request, token):
    order = services.order_from_token(token)
    return render(request, "radiology/verify.html", {"order": order}, status=200 if order else 404)


@login_required
@permission_required("radiology.view_radorder", raise_exception=True)
def home(request):
    return redirect("radiology:worklist")
