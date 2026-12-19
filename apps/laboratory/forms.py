from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledForm, StyledModelForm
from apps.hr.models import Doctor
from apps.patients.models import Patient

from .models import LabOrder, LabPanel, LabTest, ReferenceRange


class LabOrderForm(StyledForm):
    patient = forms.ModelChoiceField(label=_("Patient"), queryset=Patient.objects.all(), widget=forms.HiddenInput)
    tests = forms.ModelMultipleChoiceField(
        label=_("Tests"),
        queryset=LabTest.objects.filter(is_active=True),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    panels = forms.ModelMultipleChoiceField(
        label=_("Panels"),
        queryset=LabPanel.objects.filter(is_active=True),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    doctor = forms.ModelChoiceField(
        label=_("Ordering doctor"), queryset=Doctor.objects.filter(status="active"), required=False
    )
    external_doctor = forms.CharField(label=_("External doctor"), required=False, max_length=120)
    priority = forms.ChoiceField(label=_("Priority"), choices=LabOrder.PRIORITY, initial="routine")
    fasting = forms.BooleanField(label=_("Fasting sample"), required=False)
    notes = forms.CharField(label=_("Clinical notes"), required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def clean(self):
        data = super().clean()
        if not data.get("tests") and not data.get("panels"):
            raise forms.ValidationError(_("Choose at least one test or panel."))
        return data


class LabTestForm(StyledModelForm):
    class Meta:
        model = LabTest
        fields = [
            "code",
            "name_ar",
            "name_en",
            "category",
            "sample_type",
            "result_type",
            "choices",
            "normal_choice",
            "unit",
            "decimals",
            "price",
            "turnaround_hours",
            "is_active",
        ]


class ReferenceRangeForm(StyledModelForm):
    class Meta:
        model = ReferenceRange
        fields = [
            "test",
            "gender",
            "age_min_years",
            "age_max_years",
            "low",
            "high",
            "critical_low",
            "critical_high",
            "text",
        ]

    def clean(self):
        data = super().clean()
        low, high = data.get("low"), data.get("high")
        if low is not None and high is not None and low > high:
            self.add_error("high", _("High must be greater than low."))
        if (data.get("age_min_years") or 0) > (data.get("age_max_years") or 0):
            self.add_error("age_max_years", _("Check the age range."))
        return data


class LabPanelForm(StyledModelForm):
    class Meta:
        model = LabPanel
        fields = ["code", "name_ar", "name_en", "tests", "price", "is_active"]
        widgets = {"tests": forms.CheckboxSelectMultiple}
