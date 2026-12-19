from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledForm, StyledModelForm
from apps.core.models import Clinic
from apps.hr.models import Doctor
from apps.patients.models import Patient

from .models import DoctorLeave, DoctorSchedule


class BookingForm(StyledForm):
    patient = forms.ModelChoiceField(label=_("Patient"), queryset=Patient.objects.all(), widget=forms.HiddenInput)
    doctor = forms.ModelChoiceField(label=_("Doctor"), queryset=Doctor.objects.filter(status="active"))
    clinic = forms.ModelChoiceField(label=_("Clinic"), queryset=Clinic.objects.filter(is_active=True))
    date = forms.DateField(label=_("Date"), initial=timezone.localdate)
    slot = forms.DateTimeField(label=_("Time"), widget=forms.HiddenInput)
    source = forms.ChoiceField(label=_("Booked via"), choices=[("reception", _("Reception")), ("phone", _("Phone"))])
    is_follow_up = forms.BooleanField(label=_("Follow-up visit"), required=False)
    notes = forms.CharField(label=_("Notes"), required=False, max_length=255)


class WalkInForm(StyledForm):
    patient = forms.ModelChoiceField(label=_("Patient"), queryset=Patient.objects.all(), widget=forms.HiddenInput)
    doctor = forms.ModelChoiceField(label=_("Doctor"), queryset=Doctor.objects.filter(status="active"))
    clinic = forms.ModelChoiceField(label=_("Clinic"), queryset=Clinic.objects.filter(is_active=True))
    notes = forms.CharField(label=_("Notes"), required=False, max_length=255)


class ScheduleForm(StyledModelForm):
    class Meta:
        model = DoctorSchedule
        fields = ["branch", "doctor", "clinic", "weekday", "start_time", "end_time", "slot_minutes", "is_active"]


class LeaveForm(StyledModelForm):
    class Meta:
        model = DoctorLeave
        fields = ["doctor", "date_from", "date_to", "reason"]

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_to"] < data["date_from"]:
            raise forms.ValidationError(_("The end date is before the start date."))
        return data
