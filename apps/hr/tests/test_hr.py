import datetime as dt
import io
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.finance import selectors as ledger
from apps.finance.models import JournalEntry
from apps.hr import services, tasks
from apps.hr.models import (
    Attendance,
    Commission,
    CommissionRule,
    Employee,
    Holiday,
    LeaveRequest,
    LeaveType,
    PayrollRun,
    Shift,
    ShiftAssignment,
)
from apps.notifications.models import InAppNotification
from tests.factories import DoctorFactory, PatientFactory

pytestmark = pytest.mark.django_db
D = Decimal
DEC = dt.date(2026, 12, 1)  # a Tuesday; the default week is Sunday to Thursday


def day(n):
    return DEC.replace(day=n)


@pytest.fixture
def shift(branch):
    return Shift.objects.create(branch=branch, code="M", name_ar="صباحي", start_time="08:00", end_time="16:00")


def make_emp(branch, **kw):
    data = {
        "branch": branch,
        "name_ar": "موظف",
        "hire_date": dt.date(2020, 1, 1),
        "basic_salary": D("10000"),
        "housing_allowance": D("2500"),
        "transport_allowance": D("500"),
        "nationality": "سعودي",
    }
    data.update(kw)
    return Employee.objects.create(**data)


@pytest.fixture
def emp(branch, shift):
    e = make_emp(branch)
    ShiftAssignment.objects.create(employee=e, shift=shift, start_date=dt.date(2020, 1, 1))
    return e


# --- attendance ------------------------------------------------------------------------------------
def test_attendance_late_overtime_and_absence(emp):
    a = services.record_attendance(emp, day(1), dt.time(8, 10), dt.time(16, 0))
    assert a.status == "present" and a.late_minutes == 0  # inside the 15 minute grace
    a = services.record_attendance(emp, day(2), dt.time(8, 30), dt.time(18, 30))
    assert a.status == "late" and a.late_minutes == 30 and a.overtime_minutes == 120
    assert services.record_attendance(emp, day(3)).status == "absent"
    assert services.record_attendance(emp, day(4)).status == "off"  # Friday


def test_close_day_marks_absent_off_and_holiday(emp, branch):
    Holiday.objects.create(date=day(8), name_ar="عطلة")
    services.record_attendance(emp, day(1), dt.time(8), dt.time(16))
    assert services.close_attendance_day(day(1), branch) == 0
    services.close_attendance_day(day(3), branch)
    services.close_attendance_day(day(4), branch)
    services.close_attendance_day(day(8), branch)
    statuses = dict(Attendance.objects.filter(employee=emp).values_list("date", "status"))
    assert statuses[day(3)] == "absent" and statuses[day(4)] == "off" and statuses[day(8)] == "holiday"


def test_import_daily_and_punch_files(emp, branch):
    daily = io.BytesIO(
        (
            "\ufeffemployee,date,check_in,check_out\n"
            f"{emp.number},2026-12-01,07:55,16:05\n"
            f"{emp.number},02/12/2026,08:40,\n"
            "NOPE,2026-12-01,08:00,16:00\n"
            f"{emp.number},bad,08:00,16:00\n"
        ).encode()
    )
    result = services.import_attendance_csv(daily, branch)
    assert result["created"] == 2 and [n for n, _m in result["errors"]] == [4, 5]
    assert Attendance.objects.get(employee=emp, date=day(2)).late_minutes == 40
    punches = io.BytesIO(
        (
            "employee,timestamp\n"
            f"{emp.number},2026-12-01 16:30\n"
            f"{emp.number},2026-12-01T07:50\n"
            f"{emp.number},2026-12-03 08:00\n"
        ).encode()
    )
    result = services.import_attendance_csv(punches, branch)
    assert result == {"created": 1, "updated": 1, "errors": []}
    first = Attendance.objects.get(employee=emp, date=day(1))
    assert first.check_in == dt.time(7, 50) and first.check_out == dt.time(16, 30) and first.overtime_minutes == 40
    assert Attendance.objects.get(employee=emp, date=day(3)).check_out is None
    with pytest.raises(ValidationError):
        services.import_attendance_csv(io.BytesIO(b"name,date\nx,y\n"), branch)


# --- leave -----------------------------------------------------------------------------------------
def test_leave_flow(emp, make_user):
    annual = LeaveType.objects.get(code="annual")
    Holiday.objects.create(date=day(9), name_ar="عطلة")
    hr_user, manager = make_user("hr"), make_user("complex_manager")
    emp.user = hr_user
    emp.save()
    req = services.request_leave(emp, annual, day(6), day(12), "سفر", user=hr_user)
    assert req.days == 4  # Sun 6 – Thu 10 minus the holiday on the 9th
    assert services.leave_balance(emp, annual)["remaining"] == 26  # 30 days after five years
    with pytest.raises(ValidationError):
        services.request_leave(emp, annual, day(10), day(14))
    with pytest.raises(ValidationError):
        services.request_leave(emp, annual, day(20), dt.date(2027, 1, 30))
    with pytest.raises(PermissionDenied):
        services.decide_leave(req, hr_user, True)
    with pytest.raises(ValidationError):
        services.decide_leave(req, manager, False)
    services.decide_leave(req, manager, True)
    assert set(Attendance.objects.filter(employee=emp, status="leave").values_list("date", flat=True)) == {
        day(6),
        day(7),
        day(8),
        day(10),
    }
    assert services.leave_balance(emp, annual)["used"] == 4
    services.cancel_leave(LeaveRequest.objects.get(pk=req.pk), manager)
    assert not Attendance.objects.filter(employee=emp, status="leave").exists()


def test_sick_leave_needs_document_and_five_year_rule(emp):
    sick, annual = LeaveType.objects.get(code="sick"), LeaveType.objects.get(code="annual")
    with pytest.raises(ValidationError):
        services.request_leave(emp, sick, day(6), day(7))
    assert services.entitlement(emp, annual, 2026) == 30
    emp.hire_date = dt.date(2024, 3, 1)
    assert services.entitlement(emp, annual, 2026) == 21


# --- commissions -----------------------------------------------------------------------------------
def _paid_invoice(branch, cashier, doctor, price="1000", category="procedure"):
    inv = billing.open_draft_invoice(PatientFactory(), branch)
    billing.raise_charge(
        branch=branch,
        patient=inv.patient,
        category=category,
        code="P1",
        description="إجراء",
        price=D(price),
        invoice=inv,
        doctor=doctor,
    )
    billing.issue_invoice(inv, cashier)
    inv.refresh_from_db()
    if billing.current_shift(cashier) is None:
        billing.open_shift(cashier, branch)
    billing.record_payments(inv, cashier, [{"method": "cash", "amount": str(inv.balance)}])
    inv.refresh_from_db()
    return inv


def test_commission_rules_accrual_and_refund(branch, make_user, django_capture_on_commit_callbacks):
    cashier, manager = make_user("cashier"), make_user("complex_manager")
    doc = DoctorFactory(branch=branch)
    CommissionRule.objects.create(percent=D("5"))
    CommissionRule.objects.create(doctor=doc, percent=D("10"))
    CommissionRule.objects.create(doctor=doc, category="lab", percent=D("2"))
    assert services.commission_percent(doc, "lab") == D("2")
    assert services.commission_percent(doc, "procedure") == D("10")
    assert services.commission_percent(DoctorFactory(branch=branch), "lab") == D("5")
    with django_capture_on_commit_callbacks(execute=True):
        inv = _paid_invoice(branch, cashier, doc)
    c = Commission.objects.get(invoice=inv)
    assert inv.status == "paid" and c.base == D("1000") and c.amount == D("100")
    services.accrue_commissions(inv)  # idempotent
    assert Commission.objects.filter(invoice=inv).count() == 1
    refund = billing.request_refund(inv, cashier, inv.total / 10, "Partial")
    billing.decide_refund(refund, manager)
    with django_capture_on_commit_callbacks(execute=True):
        billing.pay_refund(refund, cashier)
    assert sum(Commission.objects.filter(invoice=inv).values_list("amount", flat=True)) == D("90")


# --- payroll ---------------------------------------------------------------------------------------
@pytest.fixture
def payroll_setup(branch, emp, make_user, django_capture_on_commit_callbacks):
    """A local employee with an absence, two unpaid leave days and overtime; a foreign doctor hired mid-month."""
    services.record_attendance(emp, day(1))  # absent
    services.record_attendance(emp, day(2), dt.time(8, 0), dt.time(18, 0))  # 2 h overtime
    manager = make_user("complex_manager")
    unpaid = services.request_leave(emp, LeaveType.objects.get(code="unpaid"), day(7), day(8))
    services.decide_leave(unpaid, manager, True)
    doc = DoctorFactory(branch=branch, basic_salary=D("20000"), hire_date=day(16), nationality="Egyptian")
    CommissionRule.objects.create(doctor=doc, percent=D("10"))
    with django_capture_on_commit_callbacks(execute=True):
        _paid_invoice(branch, make_user("cashier"), doc)
    return {"emp": emp, "doc": doc, "manager": manager, "hr": make_user("hr"), "accountant": make_user("accountant")}


def test_payroll_calculation_and_entries(branch, payroll_setup):
    s = payroll_setup
    run = services.generate_payroll(branch, 2026, 12, s["hr"])
    a = run.slips.get(employee=s["emp"])
    assert (a.absent_days, a.unpaid_leave_days, a.overtime_hours) == (1, D("2"), D("2"))
    assert a.absence_deduction == D("1300.00")  # 3 days of 13,000 / 30
    assert a.overtime_amount == D("125.00")  # 10,000 / 30 / 8 × 1.5 × 2
    assert (a.gosi_employee, a.gosi_employer) == (D("1218.75"), D("1468.75"))
    assert a.net == D("10606.25") and a.worked_days == 27
    b = run.slips.get(employee=s["doc"])
    assert b.absence_deduction == D("10000.00") and b.commission == D("100") and b.gosi_employee == 0
    assert b.gosi_employer == D("400.00") and b.net == D("10100.00")
    assert run.net == D("20706.25")
    with pytest.raises(ValidationError):
        services.generate_payroll(branch, 2026, 12, s["hr"])
    with pytest.raises(ValidationError):
        services.generate_payroll(branch, 2027, 6, s["hr"])

    services.adjust_slip(a, s["hr"], bonus=D("500"), other_deduction=D("100"), overtime_hours=D("2"), note="")
    run.refresh_from_db()
    assert run.net == D("21106.25")
    with pytest.raises(PermissionDenied):
        services.approve_payroll(run, s["hr"])  # the preparer cannot approve
    services.approve_payroll(run, s["manager"])
    run.refresh_from_db()
    assert run.status == "approved" and run.entry.status == "posted"
    assert Commission.objects.filter(doctor=s["doc"], payslip__isnull=False).count() == 1
    assert ledger.balance_of("SALARIES_PAYABLE", branch) == D("-21106.25")
    assert ledger.balance_of("GOSI_PAYABLE", branch) == D("-3087.50")
    assert ledger.balance_of("SALARIES", branch) == D("22225.00")
    assert ledger.balance_of("COMMISSIONS", branch) == D("100")
    with pytest.raises(ValidationError):
        services.adjust_slip(a, s["hr"], bonus=D("1"))

    services.pay_payroll(run, s["accountant"], "TRX-1")
    run.refresh_from_db()
    assert run.status == "paid" and ledger.balance_of("SALARIES_PAYABLE", branch) == 0
    assert ledger.balance_of("BANK", branch) == D("-21106.25")
    with pytest.raises(ValidationError):
        services.cancel_payroll(run, s["manager"])


def test_cancel_approved_payroll_reverses_and_frees_commissions(branch, payroll_setup):
    s = payroll_setup
    run = services.generate_payroll(branch, 2026, 12, s["hr"])
    services.approve_payroll(run, s["manager"])
    services.cancel_payroll(run, s["manager"])
    assert ledger.balance_of("SALARIES_PAYABLE", branch) == 0
    assert JournalEntry.objects.filter(reversal_of__isnull=False).count() == 1
    assert not Commission.objects.filter(payslip__isnull=False).exists()
    again = services.generate_payroll(branch, 2026, 12, s["hr"])
    assert again.slips.get(employee=s["doc"]).commission == D("100")


def test_approved_payroll_locks_leave_cancellation(branch, payroll_setup):
    s = payroll_setup
    run = services.generate_payroll(branch, 2026, 12, s["hr"])
    services.approve_payroll(run, s["manager"])
    with pytest.raises(ValidationError):
        services.cancel_leave(LeaveRequest.objects.get(employee=s["emp"]), s["manager"])


# --- alerts ----------------------------------------------------------------------------------------
def test_license_alerts(branch, emp, make_user):
    hr_user, staff_user = make_user("hr"), make_user("lab_tech")
    emp.license_number, emp.license_expiry, emp.user = "L-1", timezone.localdate() + dt.timedelta(days=30), staff_user
    emp.save()
    make_emp(branch, license_expiry=timezone.localdate() + dt.timedelta(days=200))
    assert tasks.license_expiry_alerts() == 2
    assert InAppNotification.objects.filter(user=hr_user).count() == 1
    assert InAppNotification.objects.filter(user=staff_user).count() == 1


# --- views and API ---------------------------------------------------------------------------------
def test_hr_pages(admin_client, emp):
    for name in [
        "hr:home",
        "hr:attendance_list",
        "hr:assignment_list",
        "hr:shift_list",
        "hr:leaverequest_list",
        "hr:payroll_list",
        "hr:payslip_list",
        "hr:commission_list",
        "hr:commissionrule_list",
        "hr:commissions_due",
        "hr:holiday_list",
        "hr:leavetype_list",
        "hr:attendance_import",
        "hr:payroll_generate",
        "hr:assignment_create",
        "hr:commissionrule_create",
    ]:
        assert admin_client.get(reverse(name)).status_code == 200, name
    assert admin_client.get(reverse("hr:employee_detail", args=[emp.pk])).status_code == 200
    assert admin_client.get(reverse("hr:attendance_import") + "?sample=1")["Content-Type"].startswith("text/csv")


def test_payroll_views(client_for, branch, payroll_setup):
    hr_c, mgr_c = client_for("hr"), client_for("complex_manager")
    resp = hr_c.post(reverse("hr:payroll_generate"), {"year": 2026, "month": 12})
    run = PayrollRun.objects.get()
    assert resp.status_code == 302 and resp.url == reverse("hr:payroll_detail", args=[run.pk])
    assert hr_c.get(resp.url).status_code == 200
    slip = run.slips.first()
    assert hr_c.get(reverse("hr:payslip_detail", args=[slip.pk])).status_code == 200
    hr_c.post(
        reverse("hr:payslip_adjust", args=[slip.pk]), {"overtime_hours": "0", "bonus": "50", "other_deduction": "0"}
    )
    slip.refresh_from_db()
    assert slip.bonus == D("50")
    hr_c.post(reverse("hr:payroll_action", args=[run.pk, "approve"]))
    assert PayrollRun.objects.get().status == "draft"  # preparer refused
    mgr_c.post(reverse("hr:payroll_action", args=[run.pk, "approve"]))
    assert PayrollRun.objects.get().status == "approved"
    for kind in ("xlsx", "bank", "register", "payslips"):
        assert hr_c.get(reverse("hr:payroll_export", args=[run.pk, kind])).status_code == 200, kind
    assert client_for("nurse").get(reverse("hr:payslip_pdf", args=[slip.pk])).status_code == 403


def test_self_service(client_for, emp):
    c = client_for("nurse")
    assert c.get(reverse("hr:me")).status_code == 404
    emp.user = c.user
    emp.save()
    annual = LeaveType.objects.get(code="annual")
    resp = c.post(
        reverse("hr:me"), {"leave_type": annual.pk, "start_date": "2026-12-06", "end_date": "2026-12-07", "reason": ""}
    )
    assert resp.status_code == 302
    req = LeaveRequest.objects.get(employee=emp)
    assert req.days == 2 and c.get(reverse("hr:me")).status_code == 200
    c.post(reverse("hr:leave_cancel", args=[req.pk]))
    assert LeaveRequest.objects.get(pk=req.pk).status == "cancelled"


def test_leave_decision_view(client_for, emp):
    req = services.request_leave(emp, LeaveType.objects.get(code="annual"), day(6), day(7))
    c = client_for("hr")
    assert c.get(reverse("hr:leaverequest_detail", args=[req.pk])).status_code == 200
    c.post(reverse("hr:leave_decide", args=[req.pk]), {"decision": "approve"})
    assert LeaveRequest.objects.get(pk=req.pk).status == "approved"


def test_attendance_manual_entry_and_import_view(client_for, emp):
    c = client_for("hr")
    resp = c.post(
        reverse("hr:attendance_create"),
        {"employee": emp.pk, "date": "2026-12-01", "check_in": "08:45", "check_out": ""},
    )
    assert resp.status_code == 302
    assert Attendance.objects.get(employee=emp).late_minutes == 45
    f = io.BytesIO(f"employee,date,check_in,check_out\n{emp.number},2026-12-02,08:00,16:00\n".encode())
    f.name = "a.csv"
    resp = c.post(reverse("hr:attendance_import"), {"file": f})
    assert resp.status_code == 200 and Attendance.objects.filter(employee=emp).count() == 2


def test_hr_api(admin_client, emp):
    services.record_attendance(emp, day(1), dt.time(8), dt.time(16))
    for path in ("hr/employees", "hr/attendance", "hr/leave-requests", "hr/payroll-runs", "hr/payslips"):
        resp = admin_client.get(f"/api/v1/{path}/")
        assert resp.status_code == 200, path
    assert admin_client.post("/api/v1/hr/attendance/", {}).status_code == 405
