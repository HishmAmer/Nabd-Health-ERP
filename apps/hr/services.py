"""HR business rules: attendance, leave, doctor commissions and payroll."""

import calendar
import csv
import datetime as dt
import io
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_time
from django.utils.translation import gettext as _

from .models import (
    Attendance,
    Commission,
    CommissionRule,
    Employee,
    Holiday,
    LeaveRequest,
    LeaveType,
    PayrollRun,
    Payslip,
    ShiftAssignment,
    default_workdays,
)

ZERO = Decimal("0")
CENT = Decimal("0.01")
DAYS_IN_PAY_MONTH = 30  # Saudi practice: the daily wage is the monthly wage over 30


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def month_bounds(year, month):
    return dt.date(year, month, 1), dt.date(year, month, calendar.monthrange(year, month)[1])


def _days(start, end):
    day = start
    while day <= end:
        yield day
        day += dt.timedelta(days=1)


def _need(user, perm):
    if user is not None and not user.has_perm(perm):
        raise PermissionDenied


# --- shifts and attendance -------------------------------------------------
def assignment_for(employee, day):
    return (
        ShiftAssignment.objects.filter(employee=employee, start_date__lte=day)
        .filter(Q(end_date__isnull=True) | Q(end_date__gte=day))
        .select_related("shift")
        .order_by("-start_date")
        .first()
    )


def is_workday(employee, day, assignment=None, holidays=None):
    if holidays is not None:
        if day in holidays:
            return False
    elif Holiday.objects.filter(date=day).exists():
        return False
    assignment = assignment if assignment is not None else assignment_for(employee, day)
    workdays = assignment.workdays if assignment else default_workdays()
    return day.weekday() in workdays


def _mins(t):
    return t.hour * 60 + t.minute


def evaluate(att):
    """Fill status, late and overtime minutes from the punches and the assigned shift."""
    if att.status in {"leave", "holiday", "off"} and not (att.check_in or att.check_out):
        return att
    assignment = assignment_for(att.employee, att.date)
    shift = att.shift or (assignment.shift if assignment else None)
    att.shift = shift
    att.late_minutes = att.overtime_minutes = 0
    if not att.check_in:
        att.status = "absent" if is_workday(att.employee, att.date, assignment) else "off"
        return att
    att.status = "present"
    if shift:
        late = _mins(att.check_in) - _mins(shift.start_time)
        if late > shift.grace_minutes:
            att.late_minutes = late
            att.status = "late"
        if att.check_out:
            worked = _mins(att.check_out) - _mins(att.check_in)
            if worked < 0:  # overnight
                worked += 24 * 60
            worked -= shift.break_minutes
            if worked > shift.minutes:
                att.overtime_minutes = worked - shift.minutes
    return att


def record_attendance(employee, day, check_in=None, check_out=None, source="manual", note=""):
    att = Attendance.objects.filter(employee=employee, date=day).first() or Attendance(employee=employee, date=day)
    if att.pk and att.status == "leave" and not (check_in or check_out):
        return att
    att.check_in, att.check_out, att.source = check_in, check_out, source
    if note:
        att.note = note
    if att.status in {"leave", "holiday", "off", "absent"} and check_in:
        att.status = "present"
    evaluate(att)
    att.save()
    return att


def _parse_day(value):
    value = (value or "").strip()
    day = parse_date(value)
    if day:
        return day
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _parse_time(value):
    value = (value or "").strip()
    if not value:
        return None
    t = parse_time(value)
    if t:
        return t.replace(second=0, microsecond=0)
    for fmt in ("%I:%M %p", "%I:%M%p"):
        try:
            return dt.datetime.strptime(value.upper(), fmt).time()
        except ValueError:
            continue
    raise ValueError(value)


ATTENDANCE_MAX_ROWS = 20000


def import_attendance_csv(fileobj, branch=None):
    """Two layouts are accepted, both with a header row.

    * Daily: ``employee, date, check_in, check_out``.
    * Raw punches from a device: ``employee, timestamp`` (or ``date, time``); the first punch of
      the day is the check-in and the last one the check-out.

    ``employee`` is the employee number or ID number.
    """
    raw = fileobj.read()
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValidationError(_("The file is empty."))
    cols = {c.strip().lower(): c for c in reader.fieldnames}
    if "employee" not in cols:
        raise ValidationError(_("The file needs an 'employee' column."))
    punches = "timestamp" in cols or ("time" in cols and "check_in" not in cols)
    staff = Employee.objects.for_branch(branch)
    lookup = {}
    for e in staff.only("id", "number", "national_id", "branch_id"):
        lookup[e.number.lower()] = e
        if e.national_id:
            lookup[e.national_id.lower()] = e
    days, errors = {}, []
    for n, row in enumerate(reader, start=2):
        if n > ATTENDANCE_MAX_ROWS + 1:
            errors.append((n, _("Only the first %(n)s rows are read.") % {"n": ATTENDANCE_MAX_ROWS}))
            break
        row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        emp = lookup.get(row.get("employee", "").lower())
        if not emp:
            errors.append((n, _("Unknown employee %(e)s.") % {"e": row.get("employee", "")}))
            continue
        try:
            if punches:
                if "timestamp" in row:
                    stamp = row["timestamp"].replace("T", " ")
                    date_part, _sep, time_part = stamp.partition(" ")
                else:
                    date_part, time_part = row.get("date", ""), row.get("time", "")
                day, t = _parse_day(date_part), _parse_time(time_part)
                if not day or not t:
                    raise ValueError
                entry = days.setdefault((emp, day), [None, None])
                entry[0] = min(filter(None, [entry[0], t]))
                entry[1] = max(filter(None, [entry[1], t]))
            else:
                day = _parse_day(row.get("date"))
                if not day:
                    raise ValueError
                days[(emp, day)] = [_parse_time(row.get("check_in")), _parse_time(row.get("check_out"))]
        except ValueError:
            errors.append((n, _("Unreadable date or time.")))
    created = updated = 0
    with transaction.atomic():
        for (emp, day), (cin, cout) in days.items():
            if cout == cin and punches:
                cout = None  # a single punch is only a check-in
            exists = Attendance.objects.filter(employee=emp, date=day).exists()
            record_attendance(emp, day, cin, cout, source="import")
            updated += exists
            created += not exists
    return {"created": created, "updated": updated, "errors": errors}


def close_attendance_day(day, branch=None):
    """Mark absences, holidays and days off for staff with no record on ``day``."""
    holidays = set(Holiday.objects.filter(date=day).values_list("date", flat=True))
    staff = Employee.objects.for_branch(branch).filter(status__in=["active", "on_leave"], hire_date__lte=day)
    have = set(Attendance.objects.filter(date=day).values_list("employee_id", flat=True))
    made = 0
    for emp in staff.exclude(pk__in=have):
        assignment = assignment_for(emp, day)
        if day in holidays:
            status = "holiday"
        elif is_workday(emp, day, assignment, holidays):
            status = "absent"
        else:
            status = "off"
        Attendance.objects.create(
            employee=emp, date=day, status=status, shift=assignment.shift if assignment else None, source="system"
        )
        made += 1
    return made


# --- leave -----------------------------------------------------------------
def leave_days(employee, start, end):
    """Working days in the range: weekly days off and public holidays are not counted."""
    holidays = set(Holiday.objects.filter(date__range=(start, end)).values_list("date", flat=True))
    return sum(1 for day in _days(start, end) if is_workday(employee, day, holidays=holidays))


def entitlement(employee, leave_type, year):
    if leave_type.code == "annual":
        # Labour law: 30 days once the employee completes five years of service.
        five_years = employee.hire_date.replace(year=employee.hire_date.year + 5)
        return 30 if five_years <= dt.date(year, 12, 31) else leave_type.annual_days
    return leave_type.annual_days


def leave_balance(employee, leave_type, year=None, exclude=None):
    year = year or timezone.localdate().year
    qs = LeaveRequest.objects.filter(employee=employee, leave_type=leave_type, start_date__year=year)
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)
    used = qs.filter(status="approved").aggregate(n=Sum("days"))["n"] or 0
    pending = qs.filter(status="requested").aggregate(n=Sum("days"))["n"] or 0
    entitled = entitlement(employee, leave_type, year)
    return {
        "type": leave_type,
        "entitled": entitled,
        "used": used,
        "pending": pending,
        "remaining": (entitled - used - pending) if entitled else None,
    }


def balances(employee, year=None):
    return [leave_balance(employee, lt, year) for lt in LeaveType.objects.all()]


def _check_leave(req):
    if req.end_date < req.start_date:
        raise ValidationError(_("The end date is before the start date."))
    overlap = LeaveRequest.objects.filter(
        employee=req.employee,
        status__in=["requested", "approved"],
        start_date__lte=req.end_date,
        end_date__gte=req.start_date,
    )
    if req.pk:
        overlap = overlap.exclude(pk=req.pk)
    if overlap.exists():
        raise ValidationError(_("This overlaps another leave request."))
    req.days = leave_days(req.employee, req.start_date, req.end_date)
    if req.days <= 0:
        raise ValidationError(_("The range has no working days."))
    if req.leave_type.needs_attachment and not req.attachment:
        raise ValidationError(_("%(t)s needs a supporting document.") % {"t": req.leave_type})
    if req.leave_type.annual_days:
        bal = leave_balance(req.employee, req.leave_type, req.start_date.year, exclude=req)
        if req.days > bal["remaining"]:
            raise ValidationError(
                _("Only %(n)s days of %(t)s are left this year.") % {"n": bal["remaining"], "t": req.leave_type}
            )


def request_leave(employee, leave_type, start_date, end_date, reason="", attachment=None, user=None):
    req = LeaveRequest(
        employee=employee,
        leave_type=leave_type,
        start_date=start_date,
        end_date=end_date,
        reason=reason,
        created_by=user,
    )
    if attachment:
        req.attachment = attachment
    _check_leave(req)
    req.save()
    from apps.notifications.services import notify_users_with_perm

    transaction.on_commit(
        lambda: notify_users_with_perm(
            "hr.approve_leaverequest",
            _("Leave request %(n)s") % {"n": req.number},
            f"{employee} · {req.leave_type} · {req.days}",
            url=f"/hr/leaverequest/{req.pk}/",
            branch=employee.branch,
        )
    )
    return req


def decide_leave(req, user, approve, note=""):
    _need(user, "hr.approve_leaverequest")
    req = LeaveRequest.objects.select_for_update().select_related("employee", "leave_type").get(pk=req.pk)
    if req.status != "requested":
        raise ValidationError(_("This request was already decided."))
    if getattr(user, "employee", None) == req.employee:
        raise PermissionDenied(_("You cannot decide your own leave."))
    if not approve and not note:
        raise ValidationError(_("Enter the reason for rejecting."))
    if approve:
        _check_leave(req)
    req.status = "approved" if approve else "rejected"
    req.decided_by, req.decided_at, req.decision_note = user, timezone.now(), note
    req.save()
    if approve:
        _mark_leave(req)
    if req.employee.user_id:
        from apps.notifications.services import notify_user

        employee_user = req.employee.user
        transaction.on_commit(
            lambda: notify_user(
                employee_user,
                _("Leave approved") if approve else _("Leave rejected"),
                f"{req.number} · {req.start_date:%Y-%m-%d} → {req.end_date:%Y-%m-%d}",
                url="/hr/me/",
                level="success" if approve else "warning",
            )
        )
    return req


def _mark_leave(req):
    holidays = set(Holiday.objects.filter(date__range=(req.start_date, req.end_date)).values_list("date", flat=True))
    for day in _days(req.start_date, req.end_date):
        if not is_workday(req.employee, day, holidays=holidays):
            continue
        Attendance.objects.update_or_create(
            employee=req.employee,
            date=day,
            defaults={
                "status": "leave",
                "check_in": None,
                "check_out": None,
                "late_minutes": 0,
                "overtime_minutes": 0,
                "source": "system",
                "note": req.number,
            },
        )


def _locked_by_payroll(employee, start, end):
    return Payslip.objects.filter(
        employee=employee,
        run__status__in=["approved", "paid"],
    ).filter(
        Q(run__year__gt=start.year) | Q(run__year=start.year, run__month__gte=start.month),
        Q(run__year__lt=end.year) | Q(run__year=end.year, run__month__lte=end.month),
    )


def cancel_leave(req, user):
    own = getattr(user, "employee", None) == req.employee
    if not own:
        _need(user, "hr.approve_leaverequest")
    if req.status not in {"requested", "approved"}:
        raise ValidationError(_("This request cannot be cancelled."))
    if req.status == "approved":
        if own and not user.has_perm("hr.approve_leaverequest"):
            raise PermissionDenied(_("Ask HR to cancel an approved leave."))
        if _locked_by_payroll(req.employee, req.start_date, req.end_date).exists():
            raise ValidationError(_("Payroll for this period is already approved."))
        Attendance.objects.filter(employee=req.employee, note=req.number, status="leave").delete()
    req.status = "cancelled"
    req.decided_by, req.decided_at = user, timezone.now()
    req.save(update_fields=["status", "decided_by", "decided_at", "updated_at"])
    return req


# --- commissions -----------------------------------------------------------
def commission_percent(doctor, category):
    if doctor.commission_percent is not None:
        return doctor.commission_percent
    rules = {
        (r.doctor_id, r.category): r.percent for r in CommissionRule.objects.filter(Q(doctor=doctor) | Q(doctor=None))
    }
    for key in ((doctor.pk, category), (doctor.pk, ""), (None, category), (None, "")):
        if key in rules:
            return rules[key]
    return settings.HR_DEFAULT_COMMISSION_PERCENT


def accrue_commissions(invoice):
    """Doctors earn once the patient's part of the invoice is settled; the base is the line net before VAT."""
    if invoice.status != "paid":
        return []
    made = []
    lines = invoice.lines.filter(status="billed", doctor__isnull=False).select_related("doctor")
    for line in lines:
        if Commission.objects.filter(charge=line, is_reversal=False).exists():
            continue
        percent = commission_percent(line.doctor, line.category)
        amount = money(line.net * percent / 100)
        if amount <= 0:
            continue
        made.append(
            Commission.objects.create(
                branch=invoice.branch,
                doctor=line.doctor,
                invoice=invoice,
                charge=line,
                base=line.net,
                percent=percent,
                amount=amount,
            )
        )
    return made


def reverse_commissions_for_refund(refund):
    invoice = refund.invoice
    total = invoice.total
    if not total:
        return []
    ratio = Decimal(refund.amount) / total
    made = []
    for c in Commission.objects.filter(invoice=invoice, is_reversal=False):
        if Commission.objects.filter(charge=c.charge, is_reversal=True, source_id=refund.pk).exists():
            continue
        amount = money(c.amount * ratio)
        if amount:
            made.append(
                Commission.objects.create(
                    branch=c.branch,
                    doctor=c.doctor,
                    invoice=invoice,
                    charge=c.charge,
                    base=-money(c.base * ratio),
                    percent=c.percent,
                    amount=-amount,
                    is_reversal=True,
                    source_id=refund.pk,
                )
            )
    return made


# --- payroll ---------------------------------------------------------------
def is_local(employee):
    nationalities = {n.lower() for n in settings.HR_LOCAL_NATIONALITIES}
    return (employee.nationality or "").strip().lower() in nationalities


def gosi(employee):
    base = min(employee.basic_salary + employee.housing_allowance, settings.HR_GOSI_SALARY_CAP)
    if is_local(employee):
        return (
            money(base * settings.HR_GOSI_LOCAL_EMPLOYEE_PERCENT / 100),
            money(base * settings.HR_GOSI_LOCAL_EMPLOYER_PERCENT / 100),
        )
    return ZERO, money(base * settings.HR_GOSI_FOREIGN_EMPLOYER_PERCENT / 100)


def _unpaid_leave_days(employee, start, end):
    total = Decimal("0")
    leaves = LeaveRequest.objects.filter(
        employee=employee, status="approved", start_date__lte=end, end_date__gte=start, leave_type__pay_percent__lt=100
    ).select_related("leave_type")
    for lv in leaves:
        days = leave_days(employee, max(lv.start_date, start), min(lv.end_date, end))
        total += Decimal(days) * (100 - lv.leave_type.pay_percent) / 100
    return total


def eligible_employees(branch, year, month):
    start, end = month_bounds(year, month)
    return Employee.objects.filter(branch=branch, status__in=["active", "on_leave"], hire_date__lte=end)


def compute_slip(slip, refresh=True):
    """``refresh`` re-reads salary, attendance and commissions; editing a slip keeps them and only re-totals."""
    emp, run = slip.employee, slip.run
    start, end = month_bounds(run.year, run.month)
    if refresh:
        slip.basic, slip.housing = emp.basic_salary, emp.housing_allowance
        slip.transport, slip.other_allowance = emp.transport_allowance, emp.other_allowance
        att = Attendance.objects.filter(employee=emp, date__range=(start, end))
        slip.absent_days = att.filter(status="absent").count()
        slip.late_minutes = att.aggregate(n=Sum("late_minutes"))["n"] or 0
        slip.overtime_hours = Decimal(att.aggregate(n=Sum("overtime_minutes"))["n"] or 0) / 60
        slip.overtime_hours = slip.overtime_hours.quantize(CENT)
        slip.unpaid_leave_days = _unpaid_leave_days(emp, start, end)
        Commission.objects.filter(payslip=slip).update(payslip=None)
        pending = Commission.objects.filter(doctor=emp, payslip__isnull=True, date__lte=end)
        if slip.pk:
            pending.update(payslip=slip)
            slip.commission = slip.commission_items.aggregate(n=Sum("amount"))["n"] or ZERO
        else:
            slip.commission = pending.aggregate(n=Sum("amount"))["n"] or ZERO
        slip.gosi_employee, slip.gosi_employer = gosi(emp)
    not_hired = (emp.hire_date - start).days if emp.hire_date > start else 0
    slip.days_in_month = DAYS_IN_PAY_MONTH
    unpaid = Decimal(slip.absent_days) + Decimal(slip.unpaid_leave_days) + min(not_hired, DAYS_IN_PAY_MONTH)
    unpaid = min(unpaid, Decimal(DAYS_IN_PAY_MONTH))
    slip.worked_days = int(DAYS_IN_PAY_MONTH - unpaid)
    daily = slip.earnings / DAYS_IN_PAY_MONTH
    slip.absence_deduction = money(daily * unpaid)
    hourly = slip.basic / DAYS_IN_PAY_MONTH / settings.HR_WORK_HOURS_PER_DAY
    slip.overtime_amount = money(hourly * settings.HR_OVERTIME_RATE * Decimal(slip.overtime_hours))
    slip.gross = money(slip.earnings + slip.overtime_amount + slip.commission + slip.bonus)
    slip.deductions = money(slip.absence_deduction + slip.gosi_employee + slip.other_deduction)
    slip.net = slip.gross - slip.deductions
    return slip


def _totals(run):
    t = run.slips.aggregate(
        gross=Sum("gross"), deductions=Sum("deductions"), net=Sum("net"), employer_gosi=Sum("gosi_employer")
    )
    for k, v in t.items():
        setattr(run, k, v or ZERO)
    run.save(update_fields=["gross", "deductions", "net", "employer_gosi", "updated_at"])
    return run


@transaction.atomic
def generate_payroll(branch, year, month, user=None):
    _need(user, "hr.add_payrollrun")
    start, _end = month_bounds(year, month)
    if start > timezone.localdate():
        raise ValidationError(_("You cannot run payroll for a future month."))
    if PayrollRun.objects.filter(branch=branch, year=year, month=month).exclude(status="cancelled").exists():
        raise ValidationError(_("Payroll for %(p)s already exists.") % {"p": f"{year}-{month:02d}"})
    staff = list(eligible_employees(branch, year, month))
    if not staff:
        raise ValidationError(_("No employees are due for this month."))
    run = PayrollRun.objects.create(branch=branch, year=year, month=month, created_by=user)
    for emp in staff:
        slip = Payslip.objects.create(run=run, employee=emp, created_by=user)
        compute_slip(slip)
        slip.save()
    return _totals(run)


@transaction.atomic
def recalc_payroll(run, user=None):
    _need(user, "hr.change_payrollrun")
    run = PayrollRun.objects.select_for_update().get(pk=run.pk)
    if not run.is_editable:
        raise ValidationError(_("Only draft payrolls can be recalculated."))
    current = set(run.slips.values_list("employee_id", flat=True))
    for emp in eligible_employees(run.branch, run.year, run.month).exclude(pk__in=current):
        Payslip.objects.create(run=run, employee=emp, created_by=user)
    for slip in run.slips.select_related("employee"):
        compute_slip(slip)
        slip.save()
    return _totals(run)


ADJUSTABLE = ("overtime_hours", "bonus", "other_deduction", "note")


@transaction.atomic
def adjust_slip(slip, user=None, **changes):
    _need(user, "hr.change_payslip")
    if not slip.run.is_editable:
        raise ValidationError(_("The payroll is no longer a draft."))
    for name, value in changes.items():
        if name in ADJUSTABLE:
            setattr(slip, name, value)
    compute_slip(slip, refresh=False)
    if slip.net < 0:
        raise ValidationError(_("Deductions exceed the pay."))
    slip.updated_by = user
    slip.save()
    _totals(slip.run)
    return slip


@transaction.atomic
def approve_payroll(run, user):
    _need(user, "hr.approve_payrollrun")
    run = PayrollRun.objects.select_for_update().get(pk=run.pk)
    if run.status != "draft":
        raise ValidationError(_("Only draft payrolls can be approved."))
    if run.created_by_id and run.created_by_id == user.pk:
        raise PermissionDenied(_("Someone other than the preparer must approve payroll."))
    if run.slips.filter(net__lt=0).exists():
        raise ValidationError(_("Some payslips have a negative net."))
    from apps.finance.services import post_payroll

    run.entry = post_payroll(run, user)
    run.status, run.approved_by, run.approved_at = "approved", user, timezone.now()
    run.save(update_fields=["status", "approved_by", "approved_at", "entry", "updated_at"])
    _tell_staff(run)
    return run


def _tell_staff(run):
    from apps.notifications.services import notify_user

    slips = list(run.slips.filter(employee__user__isnull=False).select_related("employee__user"))

    def send():
        for slip in slips:
            notify_user(
                slip.employee.user,
                _("Payslip for %(p)s") % {"p": run.period},
                _("Net pay %(n)s") % {"n": slip.net},
                url=f"/hr/payslip/{slip.pk}/pdf/",
                level="success",
            )

    transaction.on_commit(send)


@transaction.atomic
def pay_payroll(run, user, reference="", account_key="BANK"):
    _need(user, "finance.add_journalentry")
    run = PayrollRun.objects.select_for_update().get(pk=run.pk)
    if run.status != "approved":
        raise ValidationError(_("Approve the payroll before paying it."))
    from apps.finance.services import post_payroll_payment

    run.payment_reference = reference
    run.payment_entry = post_payroll_payment(run, user, account_key)
    run.status, run.paid_at = "paid", timezone.now()
    run.save(update_fields=["status", "paid_at", "payment_reference", "payment_entry", "updated_at"])
    return run


@transaction.atomic
def cancel_payroll(run, user, reason=""):
    run = PayrollRun.objects.select_for_update().get(pk=run.pk)
    if run.status == "draft":
        _need(user, "hr.change_payrollrun")
    elif run.status == "approved":
        _need(user, "hr.approve_payrollrun")
        from apps.finance.services import reverse_entry

        if run.entry_id:
            reverse_entry(run.entry, user, reason=reason or _("Payroll cancelled"))
    else:
        raise ValidationError(_("Paid payrolls cannot be cancelled."))
    Commission.objects.filter(payslip__run=run).update(payslip=None)
    run.status = "cancelled"
    run.save(update_fields=["status", "updated_at"])
    return run


def bank_rows(run):
    return [
        (s.employee.number, s.employee.name_ar, s.employee.bank_iban, s.net)
        for s in run.slips.select_related("employee").order_by("employee__name_ar")
        if s.net > 0
    ]
