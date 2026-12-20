from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from .branching import allowed_branches, can_see_all_branches
from .crud import Column, Crud
from .forms import StyledModelForm
from .models import Branch, Clinic, ClinicSettings, ImportJob, NumberSequence, Specialty
from .navigation import search_screens


@login_required
def home(request):
    employee = getattr(request.user, "employee", None)
    if employee is not None and employee.kind == "doctor" and request.user.has_perm("emr.add_visit"):
        return redirect("reports:doctor_dashboard")
    return redirect("reports:dashboard")


@login_required
@require_POST
def set_branch(request):
    if not can_see_all_branches(request.user):
        raise PermissionDenied
    branch_id = request.POST.get("branch")
    if branch_id and allowed_branches(request.user).filter(pk=branch_id).exists():
        request.session["branch_id"] = int(branch_id)
    else:
        request.session.pop("branch_id", None)
    return redirect(request.POST.get("next") or "/")


@login_required
def global_search(request):
    q = request.GET.get("q", "").strip()
    groups = []
    if len(q) >= 2:
        user, branch = request.user, request.branch
        if user.has_perm("patients.view_patient"):
            from apps.patients.selectors import search_patients

            hits = search_patients(q, branch)[:6]
            groups.append(
                (
                    _("Patients"),
                    [
                        {
                            "label": p.display_name,
                            "sub": f"{p.mrn} · {p.mobile}",
                            "url": reverse("patients:patient_detail", args=[p.pk]),
                            "icon": "user",
                        }
                        for p in hits
                    ],
                )
            )
        if user.has_perm("billing.view_invoice"):
            from apps.billing.models import Invoice

            invs = (
                Invoice.objects.for_branch(branch)
                .select_related("patient")
                .filter(Q(number__icontains=q) | Q(patient__mrn__icontains=q))[:5]
            )
            groups.append(
                (
                    _("Invoices"),
                    [
                        {
                            "label": i.number,
                            "sub": f"{i.patient.display_name} · {i.total}",
                            "icon": "receipt",
                            "url": reverse("billing:invoice_detail", args=[i.pk]),
                        }
                        for i in invs
                    ],
                )
            )
        if user.has_perm("laboratory.view_laborder"):
            from apps.laboratory.models import LabOrder

            orders = LabOrder.objects.for_branch(branch).select_related("patient").filter(number__icontains=q)[:5]
            groups.append(
                (
                    _("Lab orders"),
                    [
                        {
                            "label": o.number,
                            "sub": o.patient.display_name,
                            "icon": "flask-conical",
                            "url": reverse("laboratory:laborder_detail", args=[o.pk]),
                        }
                        for o in orders
                    ],
                )
            )
        groups.append((_("Screens"), search_screens(user, q)[:6]))
    groups = [(title, items) for title, items in groups if items]
    return render(request, "core/partials/search_results.html", {"groups": groups, "q": q})


class SettingsForm(StyledModelForm):
    class Meta:
        model = ClinicSettings
        exclude = []


@login_required
@permission_required("core.change_clinicsettings", raise_exception=True)
def settings_view(request):
    obj = ClinicSettings.load()
    form = SettingsForm(request.POST or None, request.FILES or None, instance=obj, request=request)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Settings saved."))
        return redirect("core:settings")
    links = [
        (_("Branches"), "git-branch", "core:branch_list"),
        (_("Clinics"), "door-open", "core:clinic_list"),
        (_("Specialties"), "stethoscope", "core:specialty_list"),
        (_("Document numbering"), "hash", "core:numbersequence_list"),
        (_("Data import"), "file-up", "core:import"),
        (_("Audit log"), "history", "core:audit_list"),
        (_("Sign-in log"), "log-in", "accounts:loginlog_list"),
        (_("Message templates"), "message-square-text", "notifications:messagetemplate_list"),
        (_("Service prices"), "tags", "billing:serviceitem_list"),
        (_("Chart of accounts"), "list-tree", "finance:account_list"),
    ]
    return render(request, "core/settings.html", {"form": form, "links": links})


class BranchCrud(Crud):
    model = Branch
    namespace = "core"
    fields = ["code", "name_ar", "name_en", "address", "phone", "is_active"]
    columns = [
        Column("code", link=True, ltr=True),
        Column("name_ar"),
        Column("name_en"),
        Column("phone", ltr=True),
        Column("is_active"),
    ]
    search_fields = ["code", "name_ar", "name_en"]
    ordering = ["code"]

    def get_queryset(self, request):
        return Branch.objects.all()


class SpecialtyCrud(Crud):
    model = Specialty
    namespace = "core"
    fields = ["code", "name_ar", "name_en"]
    columns = [Column("code", link=True, ltr=True), Column("name_ar"), Column("name_en")]
    search_fields = ["code", "name_ar", "name_en"]
    ordering = ["name_ar"]


class ClinicCrud(Crud):
    model = Clinic
    namespace = "core"
    fields = ["branch", "code", "name_ar", "name_en", "specialty", "room", "is_active"]
    columns = [
        Column("code", link=True, ltr=True),
        Column("name_ar"),
        Column("specialty"),
        Column("branch"),
        Column("room"),
        Column("is_active"),
    ]
    search_fields = ["code", "name_ar", "name_en"]
    filters = ["specialty", "is_active"]
    select_related = ["specialty", "branch"]
    ordering = ["branch", "code"]


class NumberSequenceCrud(Crud):
    model = NumberSequence
    namespace = "core"
    fields = ["doc_type", "prefix", "pattern", "padding", "reset_yearly"]
    columns = [
        Column("doc_type", link=True, ltr=True),
        Column("prefix", ltr=True),
        Column("pattern", ltr=True),
        Column("padding", num=True),
        Column("last_value", num=True),
        Column("reset_yearly"),
    ]
    ordering = ["doc_type"]
    allow_delete = False


class AuditCrud(Crud):
    from auditlog.models import LogEntry as model  # noqa: N813

    namespace = "core"
    slug = "audit"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("timestamp", _l("Time")),
        Column("actor", _l("User")),
        Column("action", _l("Action"), accessor=lambda e: e.get_action_display(), sortable=False),
        Column(
            "content_type",
            _l("Record type"),
            accessor=lambda e: (
                str(e.content_type.model_class()._meta.verbose_name)
                if e.content_type and e.content_type.model_class()
                else ""
            ),
            sortable=False,
        ),
        Column("object_repr", _l("Record")),
    ]
    search_fields = ["object_repr", "actor__username"]
    filters = ["action", "content_type"]
    date_filter = "timestamp"
    ordering = ["-timestamp"]
    detail_template = "core/audit_detail.html"

    def __init__(self):
        from auditlog.models import LogEntry

        self.model = LogEntry
        super().__init__()

    def get_queryset(self, request):
        return self.model.objects.select_related("actor", "content_type")

    @property
    def title_plural(self):
        return _("Audit log")


@login_required
@permission_required("core.add_importjob", raise_exception=True)
def import_view(request):
    from .imports import run_import

    if request.method == "POST":
        kind, upload = request.POST.get("kind"), request.FILES.get("file")
        if kind not in dict(ImportJob.KINDS) or not upload:
            return HttpResponseBadRequest(_("Choose a type and a file."))
        job = ImportJob.objects.create(kind=kind, file=upload)
        run_import(job, branch=request.branch or request.user.branch)
        if job.errors:
            messages.warning(request, _("Import finished with %(n)s errors.") % {"n": len(job.errors)})
        else:
            messages.success(request, _("Import finished."))
        return redirect("core:import")
    return render(request, "core/import.html", {"jobs": ImportJob.objects.all()[:20], "kinds": ImportJob.KINDS})


@login_required
def import_template(request, kind):
    from .exports import xlsx_response
    from .imports import TEMPLATES

    if kind not in TEMPLATES:
        return HttpResponseBadRequest()
    return xlsx_response(f"import-{kind}", TEMPLATES[kind], [])


# Uploads hold patient documents, so each folder needs the permission of the screen that lists it.
MEDIA_PERMISSIONS = {
    "patients": "patients.view_patientattachment",
    "radiology": "radiology.view_radorder",
    "hr": "hr.view_leaverequest",
    "imports": "core.add_importjob",
    "avatars": None,
    "settings": None,
}


@login_required
def protected_media(request, path):
    import posixpath
    from pathlib import Path

    from django.conf import settings
    from django.http import FileResponse, Http404, HttpResponse
    from django.utils._os import safe_join

    path = posixpath.normpath(path)
    folder = path.split("/", 1)[0]
    if path.startswith(("/", "..")) or folder not in MEDIA_PERMISSIONS:
        raise Http404
    perm = MEDIA_PERMISSIONS[folder]
    if perm and not request.user.has_perm(perm):
        raise PermissionDenied
    try:
        file = Path(safe_join(settings.MEDIA_ROOT, path))
    except Exception as exc:
        raise Http404 from exc
    if not file.is_file():
        raise Http404
    if settings.MEDIA_ACCEL_REDIRECT:
        response = HttpResponse()
        response["X-Accel-Redirect"] = settings.MEDIA_ACCEL_REDIRECT + path
        response["Content-Type"] = ""
    else:
        response = FileResponse(file.open("rb"))
    # An uploaded HTML or SVG file must not run scripts on this origin.
    response["Content-Security-Policy"] = "sandbox"
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=3600"
    return response
