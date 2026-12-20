from apps.core.api.base import make_viewset
from apps.core.branching import resolve_branch

from ..models import Attendance, Department, Employee, JobTitle, LeaveRequest, PayrollRun, Payslip


def employee_scoped(model, **kwargs):
    """Read-only: attendance, leave and payslips change only through the HR services."""
    base = make_viewset(model, read_only=True, **kwargs)

    def get_queryset(self):
        qs = super(cls, self).get_queryset()
        branch = resolve_branch(self.request.user, getattr(self.request, "session", None))
        return qs.filter(employee__branch=branch) if branch is not None else qs

    cls = type(base.__name__, (base,), {"get_queryset": get_queryset})
    return cls


def register(router):
    router.register(
        "hr/employees",
        make_viewset(Employee, search=["name_ar", "number"], filters=["kind", "status", "department"]),
        basename="employee",
    )
    router.register("hr/departments", make_viewset(Department), basename="department")
    router.register("hr/job-titles", make_viewset(JobTitle), basename="jobtitle")
    router.register(
        "hr/attendance",
        employee_scoped(Attendance, filters=["employee", "date", "status"], select_related=["employee"]),
        basename="attendance",
    )
    router.register(
        "hr/leave-requests",
        employee_scoped(LeaveRequest, filters=["employee", "status", "leave_type"], select_related=["employee"]),
        basename="leaverequest",
    )
    router.register(
        "hr/payroll-runs",
        make_viewset(PayrollRun, read_only=True, filters=["year", "month", "status"]),
        basename="payrollrun",
    )
    router.register(
        "hr/payslips",
        employee_scoped(Payslip, filters=["run", "employee"], select_related=["employee", "run"]),
        basename="payslip",
    )
