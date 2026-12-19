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
