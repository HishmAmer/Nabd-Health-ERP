from django.contrib.auth.decorators import login_required, permission_required
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _l

from apps.core.crud import Column, Crud

from .forms import EmployeeForm
from .models import Department, Employee, JobTitle

EMPLOYEE_SECTIONS = [
    (_l("Personal"), ["branch", "name_ar", "name_en", "national_id", "gender", "date_of_birth", "mobile", "email"]),
    (_l("Job"), ["kind", "department", "job_title", "specialty", "clinic", "hire_date", "status", "user"]),
    (_l("Doctor fees"), ["consultation_fee", "follow_up_fee"]),
    (_l("Salary"), ["basic_salary", "housing_allowance", "transport_allowance", "other_allowance", "bank_iban"]),
    (_l("Professional license"), ["license_number", "license_expiry"]),
]


class EmployeeCrud(Crud):
    model = Employee
    namespace = "hr"
    form_class = EmployeeForm
    form_sections = EMPLOYEE_SECTIONS
    columns = [
        Column("number", ltr=True, link=True),
        Column("display_name", _l("Name"), sortable=False, link=True),
        Column("kind"),
        Column("department"),
        Column("job_title"),
        Column("specialty"),
        Column("license_expiry"),
        Column("status", badge=True),
    ]
    search_fields = ["number", "name_ar", "name_en", "mobile", "national_id", "license_number"]
    filters = ["kind", "department", "status", "specialty"]
    select_related = ["department", "job_title", "specialty"]
    ordering = ["name_ar"]
    detail_fields = [
        "number",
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
        "hire_date",
        "status",
        "user",
        "consultation_fee",
        "follow_up_fee",
        "basic_salary",
        "housing_allowance",
        "transport_allowance",
        "other_allowance",
        "gross_salary",
        "bank_iban",
        "license_number",
        "license_expiry",
    ]

    def render_cell(self, obj, col):
        if col.field == "status":
            from apps.core.crud import badge

            return badge(obj.status, obj.get_status_display())
        return super().render_cell(obj, col)


class DepartmentCrud(Crud):
    model = Department
    namespace = "hr"
    fields = ["branch", "code", "name_ar", "name_en", "parent", "manager"]
    columns = [
        Column("code", link=True, ltr=True),
        Column("name_ar"),
        Column("parent"),
        Column("manager"),
        Column("branch"),
    ]
    search_fields = ["code", "name_ar", "name_en"]
    select_related = ["parent", "manager", "branch"]
    ordering = ["code"]


class JobTitleCrud(Crud):
    model = JobTitle
    namespace = "hr"
    slug = "jobtitle"
    fields = ["code", "name_ar", "name_en"]
    columns = [Column("code", link=True, ltr=True), Column("name_ar"), Column("name_en")]
    search_fields = ["code", "name_ar", "name_en"]
    ordering = ["name_ar"]


@login_required
@permission_required("hr.view_employee", raise_exception=True)
def home(request):
    from .selectors import hr_overview

    return render(request, "hr/home.html", hr_overview(request.branch))
