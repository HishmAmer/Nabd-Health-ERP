from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledForm, StyledModelForm
from apps.core.models import Clinic
from apps.hr.models import Doctor

from .models import NoteTemplate, Visit


class NotesForm(StyledModelForm):
    class Meta:
        model = Visit
        fields = ["chief_complaint", "history", "examination", "assessment", "plan", "follow_up_date"]
        widgets = {f: forms.Textarea(attrs={"rows": 4}) for f in ("history", "examination", "assessment", "plan")}


class VitalsForm(StyledModelForm):
    class Meta:
        model = Visit
        fields = ["bp_systolic", "bp_diastolic", "pulse", "temperature", "spo2", "respiratory_rate", "weight", "height"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs.update({"dir": "ltr", "inputmode": "decimal"})
        bounds = {
            "bp_systolic": (50, 260),
            "bp_diastolic": (30, 160),
            "pulse": (20, 250),
            "spo2": (50, 100),
            "respiratory_rate": (4, 80),
        }
        for name, (lo, hi) in bounds.items():
            self.fields[name].min_value, self.fields[name].max_value = lo, hi
            self.fields[name].widget.attrs.update({"min": lo, "max": hi})

    def clean(self):
        data = super().clean()
        t = data.get("temperature")
        if t is not None and not 30 <= t <= 45:
            self.add_error("temperature", _("Check the temperature value."))
        return data


class ReferralForm(StyledForm):
    to_clinic = forms.ModelChoiceField(label=_("To clinic"), queryset=Clinic.objects.filter(is_active=True))
    to_doctor = forms.ModelChoiceField(
        label=_("To doctor"), queryset=Doctor.objects.filter(status="active"), required=False
    )
    urgency = forms.ChoiceField(label=_("Urgency"), choices=[("routine", _("Routine")), ("urgent", _("Urgent"))])
    reason = forms.CharField(label=_("Reason"), widget=forms.Textarea(attrs={"rows": 2}))


class NoteTemplateForm(StyledModelForm):
    class Meta:
        model = NoteTemplate
        fields = ["specialty", "name", "history", "examination", "plan", "is_active"]
        widgets = {f: forms.Textarea(attrs={"rows": 5}) for f in ("history", "examination", "plan")}
