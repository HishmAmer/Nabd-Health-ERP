from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BilingualNameMixin, BranchModel, SoftDeleteManager
from apps.core.numbering import NumberedMixin

MONEY = {"max_digits": 12, "decimal_places": 2, "default": Decimal("0")}


class Department(BilingualNameMixin, BranchModel):
    code = models.CharField(_("code"), max_length=20)
    parent = models.ForeignKey(
        "self",
        verbose_name=_("parent department"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
    )
    manager = models.ForeignKey(
        "Employee", verbose_name=_("manager"), null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        verbose_name = _("department")
        verbose_name_plural = _("departments")
        ordering = ["code"]


class JobTitle(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)

    class Meta:
        verbose_name = _("job title")
        verbose_name_plural = _("job titles")
        ordering = ["name_ar"]


class Employee(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "employee"
    KINDS = [
        ("doctor", _("Doctor")),
        ("nurse", _("Nurse")),
        ("technician", _("Technician")),
        ("pharmacist", _("Pharmacist")),
        ("admin", _("Administrative")),
        ("other", _("Other")),
    ]
    STATUS = [("active", _("Active")), ("on_leave", _("On leave")), ("terminated", _("Terminated"))]
    GENDERS = [("M", _("Male")), ("F", _("Female"))]

    number = models.CharField(_("employee number"), max_length=30, unique=True, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        verbose_name=_("system user"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="employee",
    )
    name_ar = models.CharField(_("name (Arabic)"), max_length=150)
    name_en = models.CharField(_("name (English)"), max_length=150, blank=True)
    national_id = models.CharField(_("ID number"), max_length=30, blank=True)
    nationality = models.CharField(_("nationality"), max_length=60, blank=True)
    gender = models.CharField(_("gender"), max_length=1, choices=GENDERS, default="M")
    date_of_birth = models.DateField(_("date of birth"), null=True, blank=True)
    mobile = models.CharField(_("mobile"), max_length=20, blank=True)
    email = models.EmailField(_("email"), blank=True)
    kind = models.CharField(_("staff type"), max_length=12, choices=KINDS, default="other", db_index=True)
    department = models.ForeignKey(
        Department,
        verbose_name=_("department"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="employees",
    )
    job_title = models.ForeignKey(
        JobTitle, verbose_name=_("job title"), null=True, blank=True, on_delete=models.PROTECT, related_name="employees"
    )
    specialty = models.ForeignKey(
        "core.Specialty",
        verbose_name=_("specialty"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="doctors",
    )
    clinic = models.ForeignKey(
        "core.Clinic",
        verbose_name=_("main clinic"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="doctors",
    )
    consultation_fee = models.DecimalField(_("consultation fee"), **MONEY)
    follow_up_fee = models.DecimalField(_("follow-up fee"), **MONEY)
    hire_date = models.DateField(_("hire date"), default=timezone.localdate)
    status = models.CharField(_("status"), max_length=12, choices=STATUS, default="active", db_index=True)
    basic_salary = models.DecimalField(_("basic salary"), **MONEY)
    housing_allowance = models.DecimalField(_("housing allowance"), **MONEY)
    transport_allowance = models.DecimalField(_("transport allowance"), **MONEY)
    other_allowance = models.DecimalField(_("other allowances"), **MONEY)
    bank_iban = models.CharField(_("IBAN"), max_length=34, blank=True)
    license_number = models.CharField(_("professional license"), max_length=50, blank=True)
    license_expiry = models.DateField(_("license expiry"), null=True, blank=True)
    commission_percent = models.DecimalField(
        _("commission %"),
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=_("Overrides the commission rules when set."),
    )

    class Meta:
        verbose_name = _("employee")
        verbose_name_plural = _("employees")
        ordering = ["name_ar"]
        indexes = [models.Index(fields=["branch", "kind", "status"])]

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        name = self.name_en if get_language() == "en" and self.name_en else self.name_ar
        if self.kind == "doctor":
            return f"{_('Dr.')} {name}"
        return name

    @property
    def is_doctor(self):
        return self.kind == "doctor"

    @property
    def license_days_left(self):
        if self.license_expiry is None:
            return None
        return (self.license_expiry - timezone.localdate()).days

    @property
    def gross_salary(self):
        return self.basic_salary + self.housing_allowance + self.transport_allowance + self.other_allowance


class DoctorManager(SoftDeleteManager):
    def get_queryset(self):
        return super().get_queryset().filter(kind="doctor")


class Doctor(Employee):
    """Proxy so forms and filters can offer doctors only."""

    objects = DoctorManager()

    class Meta:
        proxy = True
        verbose_name = _("doctor")
        verbose_name_plural = _("doctors")


WEEKDAYS = [
    (0, _("Monday")),
    (1, _("Tuesday")),
    (2, _("Wednesday")),
    (3, _("Thursday")),
    (4, _("Friday")),
    (5, _("Saturday")),
    (6, _("Sunday")),
]


def default_workdays():
    return [6, 0, 1, 2, 3]  # Sunday to Thursday


class Shift(BilingualNameMixin, BranchModel):
    code = models.CharField(_("code"), max_length=20)
    start_time = models.TimeField(_("starts"))
    end_time = models.TimeField(_("ends"))
    grace_minutes = models.PositiveSmallIntegerField(_("grace minutes"), default=15)
    break_minutes = models.PositiveSmallIntegerField(_("break minutes"), default=0)

    class Meta:
        verbose_name = _("shift")
        verbose_name_plural = _("shifts")
        ordering = ["start_time"]

    @property
    def minutes(self):
        start = self.start_time.hour * 60 + self.start_time.minute
        end = self.end_time.hour * 60 + self.end_time.minute
        if end <= start:  # overnight shift
            end += 24 * 60
        return end - start - self.break_minutes


class ShiftAssignment(BaseModel):
    employee = models.ForeignKey(
        Employee, verbose_name=_("employee"), on_delete=models.CASCADE, related_name="shift_assignments"
    )
    shift = models.ForeignKey(Shift, verbose_name=_("shift"), on_delete=models.PROTECT, related_name="assignments")
    start_date = models.DateField(_("from"))
    end_date = models.DateField(_("to"), null=True, blank=True)
    workdays = models.JSONField(_("work days"), default=default_workdays)

    class Meta:
        verbose_name = _("shift assignment")
        verbose_name_plural = _("shift assignments")
        ordering = ["-start_date"]

    def __str__(self):
        return f"{self.employee} · {self.shift}"

    def works_on(self, day):
        in_range = self.start_date <= day and (self.end_date is None or day <= self.end_date)
        return in_range and day.weekday() in self.workdays


class Holiday(BilingualNameMixin, BaseModel):
    date = models.DateField(_("date"), unique=True)

    class Meta:
        verbose_name = _("public holiday")
        verbose_name_plural = _("public holidays")
        ordering = ["date"]


class Attendance(BaseModel):
    STATUS = [
        ("present", _("Present")),
        ("late", _("Late")),
        ("absent", _("Absent")),
        ("leave", _("On leave")),
        ("off", _("Day off")),
        ("holiday", _("Holiday")),
    ]
    SOURCES = [("manual", _("Manual")), ("import", _("Imported")), ("system", _("System"))]

    employee = models.ForeignKey(
        Employee, verbose_name=_("employee"), on_delete=models.CASCADE, related_name="attendance"
    )
    date = models.DateField(_("date"), db_index=True)
    shift = models.ForeignKey(Shift, verbose_name=_("shift"), null=True, blank=True, on_delete=models.SET_NULL)
    check_in = models.TimeField(_("check in"), null=True, blank=True)
    check_out = models.TimeField(_("check out"), null=True, blank=True)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="present", db_index=True)
    late_minutes = models.PositiveIntegerField(_("late minutes"), default=0)
    overtime_minutes = models.PositiveIntegerField(_("overtime minutes"), default=0)
    source = models.CharField(_("source"), max_length=10, choices=SOURCES, default="manual")
    note = models.CharField(_("note"), max_length=200, blank=True)

    class Meta:
        verbose_name = _("attendance")
        verbose_name_plural = _("attendance")
        ordering = ["-date", "employee__name_ar"]
        constraints = [models.UniqueConstraint(fields=["employee", "date"], name="attendance_once_per_day")]

    def __str__(self):
        return f"{self.employee} · {self.date}"


class LeaveType(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)
    annual_days = models.PositiveSmallIntegerField(_("days per year"), default=0, help_text=_("0 means no limit."))
    pay_percent = models.PositiveSmallIntegerField(_("paid %"), default=100)
    needs_attachment = models.BooleanField(_("needs a document"), default=False)

    class Meta:
        verbose_name = _("leave type")
        verbose_name_plural = _("leave types")
        ordering = ["code"]


class LeaveRequest(NumberedMixin, BaseModel):
    NUMBER_DOC_TYPE = "leave"
    STATUS = [
        ("requested", _("Requested")),
        ("approved", _("Approved")),
        ("rejected", _("Rejected")),
        ("cancelled", _("Cancelled")),
    ]

    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    employee = models.ForeignKey(
        Employee, verbose_name=_("employee"), on_delete=models.PROTECT, related_name="leave_requests"
    )
    leave_type = models.ForeignKey(LeaveType, verbose_name=_("leave type"), on_delete=models.PROTECT)
    start_date = models.DateField(_("from"))
    end_date = models.DateField(_("to"))
    days = models.PositiveSmallIntegerField(_("days"), default=0)
    reason = models.CharField(_("reason"), max_length=255, blank=True)
    attachment = models.FileField(_("attachment"), upload_to="hr/leave/%Y/%m/", blank=True)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="requested", db_index=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("decided by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    decided_at = models.DateTimeField(_("decided at"), null=True, blank=True)
    decision_note = models.CharField(_("decision note"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("leave request")
        verbose_name_plural = _("leave requests")
        ordering = ["-start_date"]

    def __str__(self):
        return self.number

    @property
    def branch(self):
        return self.employee.branch


class CommissionRule(BaseModel):
    """Doctor commission as a percent of the net (before VAT) of paid lines. The most specific rule wins."""

    doctor = models.ForeignKey(
        "Doctor",
        verbose_name=_("doctor"),
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="commission_rules",
        help_text=_("Empty applies to all doctors."),
    )
    category = models.CharField(
        _("service category"), max_length=20, blank=True, help_text=_("Empty applies to all categories.")
    )
    percent = models.DecimalField(_("percent"), max_digits=5, decimal_places=2)

    class Meta:
        verbose_name = _("commission rule")
        verbose_name_plural = _("commission rules")
        ordering = ["doctor__name_ar", "category"]

    def __str__(self):
        return f"{self.doctor or _('All doctors')} · {self.category or _('All services')} · {self.percent}%"


class Commission(BranchModel):
    doctor = models.ForeignKey(Employee, verbose_name=_("doctor"), on_delete=models.PROTECT, related_name="commissions")
    invoice = models.ForeignKey(
        "billing.Invoice", verbose_name=_("invoice"), on_delete=models.PROTECT, related_name="commissions"
    )
    charge = models.ForeignKey(
        "billing.ChargeItem", verbose_name=_("service"), on_delete=models.PROTECT, related_name="commissions"
    )
    date = models.DateField(_("date"), default=timezone.localdate, db_index=True)
    base = models.DecimalField(_("base"), **MONEY)
    percent = models.DecimalField(_("percent"), max_digits=5, decimal_places=2)
    amount = models.DecimalField(_("amount"), **MONEY)
    is_reversal = models.BooleanField(_("reversal"), default=False)
    source_id = models.PositiveIntegerField(_("source"), null=True, blank=True, help_text=_("Refund for reversals."))
    payslip = models.ForeignKey(
        "Payslip",
        verbose_name=_("payslip"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="commission_items",
    )

    class Meta:
        verbose_name = _("commission")
        verbose_name_plural = _("commissions")
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["charge"], condition=models.Q(is_reversal=False), name="commission_once_per_charge"
            ),
            models.UniqueConstraint(
                fields=["charge", "source_id"],
                condition=models.Q(is_reversal=True),
                name="commission_reversal_once_per_refund",
            ),
        ]

    def __str__(self):
        return f"{self.doctor} · {self.amount}"


class PayrollRun(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "payroll"
    STATUS = [
        ("draft", _("Draft")),
        ("approved", _("Approved")),
        ("paid", _("Paid")),
        ("cancelled", _("Cancelled")),
    ]

    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    year = models.PositiveSmallIntegerField(_("year"))
    month = models.PositiveSmallIntegerField(_("month"))
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="draft", db_index=True)
    gross = models.DecimalField(_("gross"), **MONEY)
    deductions = models.DecimalField(_("deductions"), **MONEY)
    net = models.DecimalField(_("net pay"), **MONEY)
    employer_gosi = models.DecimalField(_("employer GOSI"), **MONEY)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("approved by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    approved_at = models.DateTimeField(_("approved at"), null=True, blank=True)
    paid_at = models.DateTimeField(_("paid at"), null=True, blank=True)
    payment_reference = models.CharField(_("payment reference"), max_length=60, blank=True)
    entry = models.ForeignKey(
        "finance.JournalEntry",
        verbose_name=_("journal entry"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    payment_entry = models.ForeignKey(
        "finance.JournalEntry",
        verbose_name=_("payment entry"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = _("payroll run")
        verbose_name_plural = _("payroll runs")
        ordering = ["-year", "-month"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "year", "month"],
                condition=~models.Q(status="cancelled"),
                name="one_payroll_per_branch_month",
            )
        ]

    def __str__(self):
        return f"{self.number} · {self.period}"

    @property
    def period(self):
        return f"{self.year}-{self.month:02d}"

    @property
    def is_editable(self):
        return self.status == "draft"


class Payslip(BaseModel):
    run = models.ForeignKey(PayrollRun, verbose_name=_("payroll run"), on_delete=models.CASCADE, related_name="slips")
    employee = models.ForeignKey(
        Employee, verbose_name=_("employee"), on_delete=models.PROTECT, related_name="payslips"
    )
    days_in_month = models.PositiveSmallIntegerField(_("days in month"), default=30)
    worked_days = models.PositiveSmallIntegerField(_("payable days"), default=30)
    absent_days = models.PositiveSmallIntegerField(_("absent days"), default=0)
    unpaid_leave_days = models.DecimalField(_("unpaid leave days"), max_digits=5, decimal_places=1, default=0)
    late_minutes = models.PositiveIntegerField(_("late minutes"), default=0)
    overtime_hours = models.DecimalField(_("overtime hours"), max_digits=6, decimal_places=2, default=0)
    basic = models.DecimalField(_("basic salary"), **MONEY)
    housing = models.DecimalField(_("housing allowance"), **MONEY)
    transport = models.DecimalField(_("transport allowance"), **MONEY)
    other_allowance = models.DecimalField(_("other allowances"), **MONEY)
    overtime_amount = models.DecimalField(_("overtime"), **MONEY)
    commission = models.DecimalField(_("commission"), **MONEY)
    bonus = models.DecimalField(_("bonus"), **MONEY)
    absence_deduction = models.DecimalField(_("absence deduction"), **MONEY)
    gosi_employee = models.DecimalField(_("GOSI (employee)"), **MONEY)
    other_deduction = models.DecimalField(_("other deductions"), **MONEY)
    gosi_employer = models.DecimalField(_("GOSI (employer)"), **MONEY)
    gross = models.DecimalField(_("gross"), **MONEY)
    deductions = models.DecimalField(_("deductions"), **MONEY)
    net = models.DecimalField(_("net pay"), **MONEY)
    note = models.CharField(_("note"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("payslip")
        verbose_name_plural = _("payslips")
        ordering = ["employee__name_ar"]
        constraints = [models.UniqueConstraint(fields=["run", "employee"], name="payslip_once_per_run")]

    def __str__(self):
        return f"{self.employee} · {self.run.period}"

    @property
    def branch(self):
        return self.run.branch

    @property
    def earnings(self):
        return self.basic + self.housing + self.transport + self.other_allowance
