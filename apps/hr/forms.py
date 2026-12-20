from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.billing.models import CATEGORIES
from apps.core.forms import StyledForm, StyledModelForm

from . import services
from .models import WEEKDAYS, Attendance, CommissionRule, Employee, LeaveRequest, Payslip, ShiftAssignment


class EmployeeForm(StyledModelForm):
    class Meta:
        model = Employee
        fields = [
            "branch",
            "name_ar",
            "name_en",
            "national_id",
            "nationality",
            "gender",
            "date_of_birth",
            "mobile",
            "email",
            "kind",
            "department",
            "job_title",
            "specialty",
            "clinic",
            "consultation_fee",
            "follow_up_fee",
            "commission_percent",
            "hire_date",
            "status",
            "user",
            "basic_salary",
            "housing_allowance",
            "transport_allowance",
            "other_allowance",
            "bank_iban",
            "license_number",
            "license_expiry",
        ]
        widgets = {"user": forms.Select}


class ShiftAssignmentForm(StyledModelForm):
    workdays = forms.TypedMultipleChoiceField(
        label=_("Work days"), choices=WEEKDAYS, coerce=int, widget=forms.CheckboxSelectMultiple
    )

    class Meta:
        model = ShiftAssignment
        fields = ["employee", "shift", "start_date", "end_date", "workdays"]

    def clean(self):
        data = super().clean()
        if data.get("end_date") and data.get("start_date") and data["end_date"] < data["start_date"]:
            raise ValidationError(_("The end date is before the start date."))
        return data


class AttendanceForm(StyledModelForm):
    class Meta:
        model = Attendance
        fields = ["employee", "date", "check_in", "check_out", "note"]

    def save(self, commit=True):
        att = super().save(commit=False)
        att.source = "manual"
        if att.check_in and att.status in {"absent", "off", "holiday"}:
            att.status = "present"
        services.evaluate(att)
        if commit:
            att.save()
        return att


class AttendanceImportForm(StyledForm):
    file = forms.FileField(label=_("CSV file"), help_text=_("UTF-8, comma separated, with a header row."))

    def clean_file(self):
        f = self.cleaned_data["file"]
        if not f.name.lower().endswith((".csv", ".txt")):
            raise ValidationError(_("Upload a CSV file."))
        if f.size > 5 * 1024 * 1024:
            raise ValidationError(_("The file is larger than 5 MB."))
        return f


class LeaveRequestForm(StyledModelForm):
    class Meta:
        model = LeaveRequest
        fields = ["employee", "leave_type", "start_date", "end_date", "reason", "attachment"]

    def _post_clean(self):
        super()._post_clean()
        if self.errors:
            return
        try:
            services._check_leave(self.instance)
        except ValidationError as exc:
            self.add_error(None, exc)


class MyLeaveForm(StyledModelForm):
    class Meta:
        model = LeaveRequest
        fields = ["leave_type", "start_date", "end_date", "reason", "attachment"]


class DecisionForm(StyledForm):
    note = forms.CharField(label=_("Note"), max_length=255, required=False)


class PayrollGenerateForm(StyledForm):
    year = forms.IntegerField(label=_("Year"), min_value=2000, max_value=2100)
    month = forms.TypedChoiceField(label=_("Month"), coerce=int, choices=[(m, f"{m:02d}") for m in range(1, 13)])

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        self.fields["year"].initial = today.year
        self.fields["month"].initial = today.month


class PayslipAdjustForm(StyledModelForm):
    class Meta:
        model = Payslip
        fields = ["overtime_hours", "bonus", "other_deduction", "note"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("overtime_hours", "bonus", "other_deduction"):
            self.fields[name].required = False
            self.fields[name].widget.attrs.pop("required", None)

    def clean(self):
        data = super().clean()
        for name in ("overtime_hours", "bonus", "other_deduction"):
            data[name] = data.get(name) or 0
            if data[name] < 0:
                self.add_error(name, _("Enter a positive amount."))
        return data


PAY_ACCOUNTS = [("BANK", _("Bank transfer")), ("CASH", _("Cash"))]


class PayrollPayForm(StyledForm):
    account = forms.ChoiceField(label=_("Paid from"), choices=PAY_ACCOUNTS, initial="BANK")
    reference = forms.CharField(label=_("Reference"), max_length=60, required=False)


class CommissionRuleForm(StyledModelForm):
    category = forms.ChoiceField(
        label=_("Service category"),
        required=False,
        choices=[("", _("All services"))] + list(CATEGORIES),
    )

    class Meta:
        model = CommissionRule
        fields = ["doctor", "category", "percent"]

    def clean_percent(self):
        p = self.cleaned_data["percent"]
        if p < 0 or p > 100:
            raise ValidationError(_("Enter a percent between 0 and 100."))
        return p
