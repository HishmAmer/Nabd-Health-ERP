from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledModelForm

from .models import Allergy, Patient, PatientAttachment
from .selectors import find_duplicates


class PatientForm(StyledModelForm):
    confirm_duplicate = forms.BooleanField(label=_("Save anyway, this is a different person"), required=False)

    class Meta:
        model = Patient
        fields = [
            "name_ar",
            "name_en",
            "id_type",
            "national_id",
            "date_of_birth",
            "gender",
            "nationality",
            "mobile",
            "email",
            "address",
            "blood_type",
            "chronic_conditions",
            "emergency_name",
            "emergency_phone",
            "emergency_relation",
            "preferred_language",
            "notes",
        ]
        widgets = {"chronic_conditions": forms.Textarea(attrs={"rows": 2}), "notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.duplicates = []
        for name in ("mobile", "national_id", "emergency_phone"):
            self.fields[name].widget.attrs["dir"] = "ltr"
        self.fields["mobile"].widget.attrs["inputmode"] = "tel"

    def clean(self):
        data = super().clean()
        dups = find_duplicates(data.get("national_id"), data.get("mobile"), exclude_pk=self.instance.pk)
        if data.get("national_id") and dups.filter(national_id=data["national_id"]).exists():
            self.duplicates = list(dups[:5])
            raise forms.ValidationError(_("A patient with this ID number already exists."))
        if dups.exists() and not data.get("confirm_duplicate"):
            self.duplicates = list(dups[:5])
            raise forms.ValidationError(_("Possible duplicate: a patient with the same mobile exists."))
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        if obj.registered_branch_id is None and self.request is not None:
            obj.registered_branch = getattr(self.request, "branch", None) or getattr(self.request.user, "branch", None)
        if commit:
            obj.save()
        return obj


class AllergyForm(StyledModelForm):
    class Meta:
        model = Allergy
        fields = ["kind", "allergen", "reaction", "severity"]


class AttachmentForm(StyledModelForm):
    class Meta:
        model = PatientAttachment
        fields = ["category", "title", "file", "notes"]


class MergeForm(forms.Form):
    duplicate = forms.ModelChoiceField(
        label=_("Duplicate file to merge into this one"), queryset=Patient.objects.none()
    )

    def __init__(self, *args, patient=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["duplicate"].queryset = Patient.objects.exclude(pk=patient.pk).filter(merged_into__isnull=True)
        self.fields["duplicate"].widget.attrs["class"] = "select"
