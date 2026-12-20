from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.branching import default_branch
from apps.core.crud import Column, Crud, badge
from apps.core.exports import pdf_response, xlsx_response

from . import selectors, services
from .forms import (
    AttendanceForm,
    AttendanceImportForm,
    CommissionRuleForm,
    DecisionForm,
    EmployeeForm,
    LeaveRequestForm,
    MyLeaveForm,
    PayrollGenerateForm,
    PayrollPayForm,
    PayslipAdjustForm,
    ShiftAssignmentForm,
)
from .models import (
    Attendance,
    Commission,
    CommissionRule,
    Department,
    Employee,
    Holiday,
    JobTitle,
    LeaveRequest,
    LeaveType,
    PayrollRun,
    Payslip,
    Shift,
    ShiftAssignment,
)

EMPLOYEE_SECTIONS = [
    (
        _l("Personal"),
        ["branch", "name_ar", "name_en", "national_id", "nationality", "gender", "date_of_birth", "mobile", "email"],
    ),
    (_l("Job"), ["kind", "department", "job_title", "specialty", "clinic", "hire_date", "status", "user"]),
    (_l("Doctor fees"), ["consultation_fee", "follow_up_fee", "commission_percent"]),
    (_l("Salary"), ["basic_salary", "housing_allowance", "transport_allowance", "other_allowance", "bank_iban"]),
    (_l("Professional license"), ["license_number", "license_expiry"]),
]


def _run(request, fn, ok):
    try:
        result = fn()
        messages.success(request, ok)
        return result
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, exc.messages[0] if hasattr(exc, "messages") else (str(exc) or _("Not allowed.")))
    return None


class StatusCrud(Crud):
    def render_cell(self, obj, col):
        if col.field == "status":
            return badge(obj.status, obj.get_status_display())
        return super().render_cell(obj, col)


class EmployeeScopedCrud(StatusCrud):
    """Models without their own branch follow the employee's branch."""

    branch_path = "employee__branch"

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        branch = getattr(request, "branch", None)
        return qs.filter(**{self.branch_path: branch}) if branch is not None else qs


class EmployeeCrud(StatusCrud):
    model = Employee
    namespace = "hr"
    icon = "id-card"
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
    detail_template = "hr/employee_detail.html"
    detail_fields = [
        "number",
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
        "hire_date",
        "status",
        "user",
        "consultation_fee",
        "follow_up_fee",
        "commission_percent",
        "basic_salary",
        "housing_allowance",
        "transport_allowance",
        "other_allowance",
        "gross_salary",
        "bank_iban",
        "license_number",
        "license_expiry",
    ]

    def extra_detail_context(self, request, obj):
        return {
            "balances": services.balances(obj),
            "assignment": services.assignment_for(obj, timezone.localdate()),
            "recent_attendance": obj.attendance.select_related("shift")[:10],
            "payslips": obj.payslips.select_related("run").exclude(run__status="cancelled")[:6],
            "leaves": obj.leave_requests.select_related("leave_type")[:6],
        }


class DepartmentCrud(Crud):
    model = Department
    namespace = "hr"
    icon = "network"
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
    icon = "briefcase"
    fields = ["code", "name_ar", "name_en"]
    columns = [Column("code", link=True, ltr=True), Column("name_ar"), Column("name_en")]
    search_fields = ["code", "name_ar", "name_en"]
    ordering = ["name_ar"]


class ShiftCrud(Crud):
    model = Shift
    namespace = "hr"
    icon = "clock"
    fields = ["branch", "code", "name_ar", "name_en", "start_time", "end_time", "grace_minutes", "break_minutes"]
    columns = [
        Column("code", link=True, ltr=True),
        Column("name_ar"),
        Column("start_time", ltr=True),
        Column("end_time", ltr=True),
        Column("grace_minutes", num=True),
        Column("branch"),
    ]
    search_fields = ["code", "name_ar", "name_en"]
    ordering = ["start_time"]


class AssignmentCrud(EmployeeScopedCrud):
    model = ShiftAssignment
    namespace = "hr"
    slug = "assignment"
    icon = "calendar-clock"
    form_class = ShiftAssignmentForm
    columns = [
        Column("employee", link=True),
        Column("shift"),
        Column("start_date"),
        Column("end_date"),
        Column("workdays", _l("Work days"), sortable=False),
    ]
    search_fields = ["employee__name_ar", "employee__number"]
    filters = ["shift"]
    select_related = ["employee", "shift"]
    ordering = ["-start_date"]

    def render_cell(self, obj, col):
        if col.field == "workdays":
            from .models import WEEKDAYS

            names = dict(WEEKDAYS)
            return "، ".join(str(names[d]) for d in sorted(obj.workdays, key=lambda d: (d + 1) % 7))
        return super().render_cell(obj, col)


class HolidayCrud(Crud):
    model = Holiday
    namespace = "hr"
    icon = "calendar-heart"
    fields = ["date", "name_ar", "name_en"]
    columns = [Column("date", link=True), Column("name_ar"), Column("name_en")]
    ordering = ["-date"]


class AttendanceCrud(EmployeeScopedCrud):
    model = Attendance
    namespace = "hr"
    icon = "fingerprint"
    form_class = AttendanceForm
    list_template = "hr/attendance_list.html"
    columns = [
        Column("date"),
        Column("employee", link=True),
        Column("shift"),
        Column("check_in", ltr=True),
        Column("check_out", ltr=True),
        Column("late_minutes", num=True),
        Column("overtime_minutes", num=True),
        Column("status", badge=True),
        Column("source"),
    ]
    search_fields = ["employee__name_ar", "employee__number"]
    filters = ["status", "employee__department", "source"]
    date_filter = "date"
    select_related = ["employee", "shift"]
    ordering = ["-date", "employee__name_ar"]

    def can_edit(self, request, obj):
        locked = services._locked_by_payroll(obj.employee, obj.date, obj.date).exists()
        return not locked and super().can_edit(request, obj)

    can_delete = can_edit


class LeaveTypeCrud(Crud):
    model = LeaveType
    namespace = "hr"
    slug = "leavetype"
    icon = "tags"
    fields = ["code", "name_ar", "name_en", "annual_days", "pay_percent", "needs_attachment"]
    columns = [
        Column("code", link=True, ltr=True),
        Column("name_ar"),
        Column("annual_days", num=True),
        Column("pay_percent", num=True),
        Column("needs_attachment"),
    ]
    ordering = ["code"]


class LeaveCrud(EmployeeScopedCrud):
    model = LeaveRequest
    namespace = "hr"
    slug = "leaverequest"
    icon = "plane"
    form_class = LeaveRequestForm
    detail_template = "hr/leave_detail.html"
    columns = [
        Column("number", link=True, ltr=True),
        Column("employee"),
        Column("leave_type"),
        Column("start_date"),
        Column("end_date"),
        Column("days", num=True),
        Column("status", badge=True),
    ]
    search_fields = ["number", "employee__name_ar", "employee__number"]
    filters = ["status", "leave_type", "employee__department"]
    date_filter = "start_date"
    select_related = ["employee", "leave_type", "decided_by"]
    ordering = ["-start_date"]
    allow_delete = False

    def can_edit(self, request, obj):
        return obj.status == "requested" and super().can_edit(request, obj)

    def on_saved(self, request, obj, created):
        if created:  # the form already ran the leave rules
            from apps.notifications.services import notify_users_with_perm

            notify_users_with_perm(
                "hr.approve_leaverequest",
                _("Leave request %(n)s") % {"n": obj.number},
                f"{obj.employee} · {obj.leave_type} · {obj.days}",
                url=f"/hr/leaverequest/{obj.pk}/",
                branch=obj.employee.branch,
            )

    def extra_detail_context(self, request, obj):
        return {
            "balance": services.leave_balance(obj.employee, obj.leave_type, obj.start_date.year),
            "decision_form": DecisionForm(),
            "can_decide": obj.status == "requested"
            and request.user.has_perm("hr.approve_leaverequest")
            and getattr(request.user, "employee", None) != obj.employee,
            "can_cancel": obj.status in {"requested", "approved"} and request.user.has_perm("hr.approve_leaverequest"),
        }


class CommissionRuleCrud(Crud):
    model = CommissionRule
    namespace = "hr"
    slug = "commissionrule"
    icon = "percent"
    form_class = CommissionRuleForm
    columns = [Column("doctor", link=True), Column("category"), Column("percent", num=True)]
    search_fields = ["doctor__name_ar"]
    select_related = ["doctor"]
    ordering = ["doctor__name_ar", "category"]

    def render_cell(self, obj, col):
        if col.field == "doctor":
            return obj.doctor or _("All doctors")
        if col.field == "category":
            from apps.billing.models import CATEGORIES

            return dict(CATEGORIES).get(obj.category, _("All services"))
        return super().render_cell(obj, col)


class CommissionCrud(Crud):
    model = Commission
    namespace = "hr"
    icon = "hand-coins"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("date"),
        Column("doctor"),
        Column("invoice", ltr=True),
        Column("charge", _l("Service")),
        Column("base", num=True),
        Column("percent", num=True),
        Column("amount", num=True),
        Column("payslip", _l("Settled in")),
    ]
    search_fields = ["doctor__name_ar", "invoice__number"]
    filters = ["doctor", "is_reversal"]
    date_filter = "date"
    select_related = ["doctor", "invoice", "charge", "payslip__run"]
    ordering = ["-date", "-id"]

    def render_cell(self, obj, col):
        if col.field == "payslip":
            return obj.payslip.run.period if obj.payslip_id else "—"
        return super().render_cell(obj, col)


class PayrollCrud(StatusCrud):
    model = PayrollRun
    namespace = "hr"
    slug = "payroll"
    icon = "wallet"
    allow_create = allow_edit = allow_delete = False
    detail_template = "hr/payroll_detail.html"
    list_template = "hr/payroll_list.html"
    columns = [
        Column("number", link=True, ltr=True),
        Column("period", _l("Month"), sortable=False),
        Column("branch"),
        Column("gross", num=True),
        Column("deductions", num=True),
        Column("net", num=True),
        Column("status", badge=True),
    ]
    filters = ["status", "year"]
    select_related = ["branch", "approved_by", "entry", "payment_entry"]
    ordering = ["-year", "-month"]

    def extra_detail_context(self, request, obj):
        slips = obj.slips.select_related("employee", "employee__department")
        return {
            "slips": slips,
            "sums": slips.aggregate(
                basic=Sum("basic"),
                allowances=Sum("housing") + Sum("transport") + Sum("other_allowance"),
                overtime=Sum("overtime_amount"),
                commission=Sum("commission"),
                bonus=Sum("bonus"),
                absence=Sum("absence_deduction"),
                gosi=Sum("gosi_employee"),
                other=Sum("other_deduction"),
            ),
            "pay_form": PayrollPayForm(),
        }


class PayslipCrud(EmployeeScopedCrud):
    model = Payslip
    namespace = "hr"
    icon = "receipt"
    allow_create = allow_edit = allow_delete = False
    detail_template = "hr/payslip_detail.html"
    columns = [
        Column("employee", link=True),
        Column("run__period", _l("Month"), sortable=False),
        Column("worked_days", num=True),
        Column("gross", num=True),
        Column("deductions", num=True),
        Column("net", num=True),
        Column("run__status", _l("Status"), sortable=False),
    ]
    search_fields = ["employee__name_ar", "employee__number"]
    filters = ["run"]
    select_related = ["employee", "run"]
    ordering = ["-run__year", "-run__month", "employee__name_ar"]

    def get_queryset(self, request):
        return super().get_queryset(request).exclude(run__status="cancelled")

    def extra_detail_context(self, request, obj):
        return {
            "form": PayslipAdjustForm(instance=obj) if obj.run.is_editable else None,
            "commissions": obj.commission_items.select_related("invoice", "charge"),
        }


# --- function views ------------------------------------------------------------------------------
@login_required
@permission_required("hr.view_employee", raise_exception=True)
def home(request):
    ctx = selectors.hr_overview(request.branch)
    return render(request, "hr/home.html", ctx)


SAMPLE_CSV = (
    "employee,date,check_in,check_out\n"
    "EMP-2026-000001,2026-01-04,07:58,16:05\n"
    "EMP-2026-000002,2026-01-04,08:21,16:00\n"
)


@login_required
@permission_required("hr.add_attendance", raise_exception=True)
def attendance_import(request):
    if request.GET.get("sample"):
        response = HttpResponse(SAMPLE_CSV, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="attendance-sample.csv"'
        return response
    result = None
    form = AttendanceImportForm(request.POST or None, request.FILES or None, request=request)
    if request.method == "POST" and form.is_valid():
        try:
            result = services.import_attendance_csv(form.cleaned_data["file"], request.branch)
            messages.success(
                request, _("%(c)s added, %(u)s updated.") % {"c": result["created"], "u": result["updated"]}
            )
        except ValidationError as exc:
            form.add_error("file", exc)
    return render(request, "hr/attendance_import.html", {"form": form, "result": result})


@login_required
@permission_required("hr.add_attendance", raise_exception=True)
@require_POST
def attendance_close(request):
    from django.utils.dateparse import parse_date

    day = parse_date(request.POST.get("date") or "")
    if not day or day >= timezone.localdate():
        messages.error(request, _("Pick a past day."))
    else:
        n = services.close_attendance_day(day, request.branch)
        messages.success(request, _("%(n)s records added for %(d)s.") % {"n": n, "d": day.isoformat()})
    return redirect("hr:attendance_list")


def _leave(request, pk):
    return get_object_or_404(LeaveCrud().get_queryset(request), pk=pk)


@login_required
@require_POST
def leave_decide(request, pk):
    req = _leave(request, pk)
    form = DecisionForm(request.POST)
    form.is_valid()
    approve = request.POST.get("decision") == "approve"
    _run(
        request,
        lambda: services.decide_leave(req, request.user, approve, form.cleaned_data.get("note", "")),
        _("Leave approved.") if approve else _("Leave rejected."),
    )
    return redirect("hr:leaverequest_detail", pk)


@login_required
@require_POST
def leave_cancel(request, pk):
    req = get_object_or_404(LeaveRequest, pk=pk)
    own = getattr(request.user, "employee", None) == req.employee
    if not own:
        req = _leave(request, pk)
    _run(request, lambda: services.cancel_leave(req, request.user), _("Leave cancelled."))
    if own and not request.user.has_perm("hr.view_leaverequest"):
        return redirect("hr:me")
    return redirect("hr:leaverequest_detail", pk)


@login_required
def me(request):
    """Self service: any user linked to an employee record sees their leave, attendance and payslips."""
    emp = getattr(request.user, "employee", None)
    if emp is None:
        return render(request, "hr/me.html", {"emp": None}, status=404)
    form = MyLeaveForm(request.POST or None, request.FILES or None, request=request)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.request_leave(
                emp, d["leave_type"], d["start_date"], d["end_date"], d["reason"], d.get("attachment"), request.user
            )
            messages.success(request, _("Leave request sent."))
            return redirect("hr:me")
        except ValidationError as exc:
            form.add_error(None, exc)
    ctx = {
        "emp": emp,
        "form": form,
        "balances": services.balances(emp),
        "leaves": emp.leave_requests.select_related("leave_type")[:12],
        "attendance": emp.attendance.select_related("shift")[:14],
        "payslips": emp.payslips.select_related("run").filter(run__status__in=["approved", "paid"])[:12],
        "assignment": services.assignment_for(emp, timezone.localdate()),
    }
    return render(request, "hr/me.html", ctx)


def _payroll(request, pk):
    return get_object_or_404(PayrollCrud().get_queryset(request), pk=pk)


@login_required
@permission_required("hr.add_payrollrun", raise_exception=True)
def payroll_generate(request):
    form = PayrollGenerateForm(request.POST or None, request=request)
    if request.method == "POST" and form.is_valid():
        branch = default_branch(request)
        try:
            run = services.generate_payroll(branch, form.cleaned_data["year"], form.cleaned_data["month"], request.user)
            messages.success(request, _("Payroll prepared for %(n)s employees.") % {"n": run.slips.count()})
            return redirect("hr:payroll_detail", run.pk)
        except ValidationError as exc:
            form.add_error(None, exc)
    return render(request, "hr/payroll_generate.html", {"form": form, "branch": default_branch(request)})


@login_required
@require_POST
def payroll_action(request, pk, action):
    run = _payroll(request, pk)
    user = request.user
    if action == "recalc":
        _run(request, lambda: services.recalc_payroll(run, user), _("Payroll recalculated."))
    elif action == "approve":
        _run(request, lambda: services.approve_payroll(run, user), _("Payroll approved and posted."))
    elif action == "pay":
        form = PayrollPayForm(request.POST)
        if form.is_valid():
            _run(
                request,
                lambda: services.pay_payroll(run, user, form.cleaned_data["reference"], form.cleaned_data["account"]),
                _("Salaries marked as paid."),
            )
    elif action == "cancel":
        _run(request, lambda: services.cancel_payroll(run, user), _("Payroll cancelled."))
    else:
        raise Http404
    return redirect("hr:payroll_detail", pk)


@login_required
@permission_required("hr.print_payrollrun", raise_exception=True)
def payroll_export(request, pk, kind):
    run = _payroll(request, pk)
    slips = run.slips.select_related("employee", "employee__department", "employee__job_title")
    if kind == "bank":
        rows = services.bank_rows(run)
        return xlsx_response(
            f"{run.number}-bank", [_("Employee number"), _("Name"), _("IBAN"), _("Net pay")], rows, title=run.period
        )
    if kind == "xlsx":
        headers = [
            _("Employee number"),
            _("Name"),
            _("Payable days"),
            _("Basic salary"),
            _("Allowances"),
            _("Overtime"),
            _("Commission"),
            _("Bonus"),
            _("Absence deduction"),
            _("GOSI (employee)"),
            _("Other deductions"),
            _("Net pay"),
            _("GOSI (employer)"),
        ]
        rows = [
            (
                s.employee.number,
                s.employee.name_ar,
                s.worked_days,
                s.basic,
                s.housing + s.transport + s.other_allowance,
                s.overtime_amount,
                s.commission,
                s.bonus,
                s.absence_deduction,
                s.gosi_employee,
                s.other_deduction,
                s.net,
                s.gosi_employer,
            )
            for s in slips
        ]
        return xlsx_response(run.number, headers, rows, title=run.period)
    if kind == "register":
        return pdf_response(run.number, "hr/pdf/register.html", {"run": run, "slips": slips}, request)
    if kind == "payslips":
        return pdf_response(f"{run.number}-payslips", "hr/pdf/payslip.html", {"slips": slips}, request)
    raise Http404


@login_required
@require_POST
def payslip_adjust(request, pk):
    slip = get_object_or_404(PayslipCrud().get_queryset(request), pk=pk)
    form = PayslipAdjustForm(request.POST, instance=Payslip.objects.get(pk=pk))
    if form.is_valid():
        _run(request, lambda: services.adjust_slip(slip, request.user, **form.cleaned_data), _("Payslip updated."))
    else:
        messages.error(request, next(iter(form.errors.values()))[0])
    return redirect("hr:payslip_detail", pk)


@login_required
def payslip_pdf(request, pk):
    slip = get_object_or_404(Payslip.objects.select_related("employee", "run"), pk=pk)
    own = slip.employee.user_id == request.user.pk and slip.run.status in {"approved", "paid"}
    if not own:
        if not request.user.has_perm("hr.print_payslip"):
            raise PermissionDenied
        slip = get_object_or_404(PayslipCrud().get_queryset(request), pk=pk)
    return pdf_response(
        f"payslip-{slip.run.period}-{slip.employee.number}", "hr/pdf/payslip.html", {"slips": [slip]}, request
    )


@login_required
@permission_required("hr.view_commission", raise_exception=True)
def commissions_summary(request):
    return render(request, "hr/commissions.html", {"rows": selectors.unsettled_commissions(request.branch)})
