from django import forms

from apps.core.forms import StyledModelForm

from .models import Employee


class EmployeeForm(StyledModelForm):
    class Meta:
        model = Employee
        fields = [
            "branch",
            "name_ar",
            "name_en",
            "national_id",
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
