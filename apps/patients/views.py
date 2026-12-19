import copy

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.crud import Column, Crud
from apps.core.exports import pdf_response
from apps.core.qr import qr_svg

from .forms import AllergyForm, AttachmentForm, MergeForm, PatientForm
from .models import Allergy, Patient, PatientAttachment
from .selectors import search_patients
from .services import merge_patients
from .tabs import TABS, visible_tabs


class PatientCrud(Crud):
    model = Patient
    namespace = "patients"
    form_class = PatientForm
    form_template = "patients/patient_form.html"
    detail_template = "patients/patient_detail.html"
    columns = [
        Column("mrn", ltr=True, link=True),
        Column("display_name", _l("Name"), sortable=False, link=True),
        Column("mobile", ltr=True),
        Column("age", _l("Age"), num=True, sortable=False),
        Column("gender"),
        Column("national_id", ltr=True),
        Column("created_at", _l("Registered")),
    ]
    filters = ["gender", "blood_type"]
    date_filter = "created_at"
    ordering = ["-created_at"]
    empty_text = _l("Register the first patient to start booking appointments.")

    def get_queryset(self, request):
        return Patient.objects.filter(merged_into__isnull=True)

    def apply_filters(self, request, qs):
        q = request.GET.get("q", "").strip()
        if not q:
            return super().apply_filters(request, qs)
        params = request.GET.copy()
        params.pop("q")
        scoped = copy.copy(request)
        scoped.GET = params
        qs = super().apply_filters(scoped, search_patients(q))
        return qs if params.get("o") else qs.order_by("-rank", "name_ar")

    def extra_detail_context(self, request, obj):
        tabs = visible_tabs(request.user)
        return {
            "tabs": tabs,
            "allergies": obj.allergies.all(),
            "allergy_form": AllergyForm(request=request),
        }


@login_required
def patient_tab(request, pk, tab):
    patient = get_object_or_404(Patient, pk=pk)
    for key, _label, _icon, perm, handler in TABS:
        if key == tab:
            if not request.user.has_perm(perm):
                raise PermissionDenied
            template, ctx = handler(request, patient)
            return render(request, template, {"patient": patient, "object": patient, **ctx})
    raise Http404


@login_required
@permission_required("patients.add_allergy", raise_exception=True)
@require_POST
def add_allergy(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    form = AllergyForm(request.POST, request=request)
    if form.is_valid():
        allergy = form.save(commit=False)
        allergy.patient = patient
        allergy.save()
        messages.success(request, _("Allergy recorded."))
    else:
        messages.error(request, _("Enter the allergen."))
    return render(
        request,
        "patients/_allergies.html",
        {"object": patient, "allergies": patient.allergies.all(), "allergy_form": AllergyForm(request=request)},
    )


@login_required
@permission_required("patients.delete_allergy", raise_exception=True)
@require_POST
def remove_allergy(request, pk):
    allergy = get_object_or_404(Allergy, pk=pk)
    patient = allergy.patient
    allergy.delete()
    return render(
        request,
        "patients/_allergies.html",
        {"object": patient, "allergies": patient.allergies.all(), "allergy_form": AllergyForm(request=request)},
    )


@login_required
@permission_required("patients.add_patientattachment", raise_exception=True)
@require_POST
def upload_attachment(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    form = AttachmentForm(request.POST, request.FILES, request=request)
    if form.is_valid():
        att = form.save(commit=False)
        att.patient = patient
        att.save()
        messages.success(request, _("File uploaded."))
    else:
        messages.error(request, _("Choose a category, a title and a file."))
    return redirect(reverse("patients:patient_detail", args=[pk]) + "?tab=attachments")


@login_required
@permission_required("patients.delete_patientattachment", raise_exception=True)
@require_POST
def delete_attachment(request, pk):
    att = get_object_or_404(PatientAttachment, pk=pk)
    att.delete()
    messages.success(request, _("Deleted."))
    return redirect(reverse("patients:patient_detail", args=[att.patient_id]) + "?tab=attachments")


@login_required
@permission_required("patients.change_patient", raise_exception=True)
def merge(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    form = MergeForm(request.POST or None, patient=patient)
    if request.method == "POST" and form.is_valid():
        try:
            merge_patients(patient, form.cleaned_data["duplicate"])
            messages.success(request, _("Files merged. All records now belong to this file."))
            return redirect("patients:patient_detail", pk)
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
    return render(request, "patients/merge.html", {"object": patient, "form": form})


@login_required
@permission_required("patients.print_patient", raise_exception=True)
def patient_card(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    verify = request.build_absolute_uri(reverse("patients:patient_detail", args=[pk]))
    return pdf_response(
        f"card-{patient.mrn}",
        "patients/pdf/card.html",
        {"patient": patient, "qr": qr_svg(f"{patient.mrn}|{verify}", box_size=4)},
        request,
    )


@login_required
def patient_lookup(request):
    """Autocomplete used by booking and billing forms."""
    if not request.user.has_perm("patients.view_patient"):
        raise PermissionDenied
    q = request.GET.get("q") or request.GET.get("patient_q") or ""
    results = search_patients(q)[:8] if len(q.strip()) >= 2 else []
    return render(
        request, "patients/_lookup.html", {"results": results, "q": q, "target": request.GET.get("target", "patient")}
    )
