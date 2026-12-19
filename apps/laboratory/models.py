from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BilingualNameMixin, BranchModel
from apps.core.numbering import NumberedMixin

MONEY = {"max_digits": 12, "decimal_places": 2, "default": Decimal("0")}
VALUE = {"max_digits": 12, "decimal_places": 3, "null": True, "blank": True}


class LabTest(BilingualNameMixin, BaseModel):
    CATEGORIES = [
        ("hematology", _("Hematology")),
        ("chemistry", _("Clinical chemistry")),
        ("hormones", _("Hormones")),
        ("immunology", _("Immunology & serology")),
        ("microbiology", _("Microbiology")),
        ("urine", _("Urine & stool")),
        ("coagulation", _("Coagulation")),
        ("other", _("Other")),
    ]
    SAMPLES = [
        ("blood", _("Whole blood (EDTA)")),
        ("serum", _("Serum")),
        ("plasma", _("Citrated plasma")),
        ("urine", _("Urine")),
        ("stool", _("Stool")),
        ("swab", _("Swab")),
        ("other", _("Other")),
    ]
    RESULT_TYPES = [("numeric", _("Numeric")), ("text", _("Text")), ("choice", _("Choice"))]

    code = models.CharField(_("code"), max_length=20, unique=True)
    category = models.CharField(_("section"), max_length=16, choices=CATEGORIES, default="chemistry")
    sample_type = models.CharField(_("sample"), max_length=10, choices=SAMPLES, default="serum")
    result_type = models.CharField(_("result type"), max_length=10, choices=RESULT_TYPES, default="numeric")
    choices = models.CharField(
        _("allowed answers"), max_length=255, blank=True, help_text=_("Comma separated, for choice results.")
    )
    normal_choice = models.CharField(_("normal answer"), max_length=60, blank=True)
    unit = models.CharField(_("unit"), max_length=30, blank=True)
    decimals = models.PositiveSmallIntegerField(_("decimal places"), default=1)
    price = models.DecimalField(_("price"), **MONEY)
    turnaround_hours = models.PositiveSmallIntegerField(_("turnaround (hours)"), default=24)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("lab test")
        verbose_name_plural = _("lab tests")
        ordering = ["category", "code"]

    def __str__(self):
        return f"{self.code} · {self.name}"

    @property
    def choice_list(self):
        return [c.strip() for c in self.choices.split(",") if c.strip()]


class ReferenceRange(models.Model):
    """Ranges by sex and age; the most specific match wins (see selectors.reference_range_for)."""

    GENDERS = [("", _("Any")), ("M", _("Male")), ("F", _("Female"))]
    test = models.ForeignKey(LabTest, on_delete=models.CASCADE, related_name="ranges")
    gender = models.CharField(_("sex"), max_length=1, choices=GENDERS, blank=True)
    age_min_years = models.PositiveSmallIntegerField(_("from age (years)"), default=0)
    age_max_years = models.PositiveSmallIntegerField(_("to age (years)"), default=150)
    low = models.DecimalField(_("low"), **VALUE)
    high = models.DecimalField(_("high"), **VALUE)
    critical_low = models.DecimalField(_("critical low"), **VALUE)
    critical_high = models.DecimalField(_("critical high"), **VALUE)
    text = models.CharField(_("range text"), max_length=120, blank=True)

    class Meta:
        verbose_name = _("reference range")
        verbose_name_plural = _("reference ranges")
        ordering = ["test", "gender", "age_min_years"]

    def __str__(self):
        return self.display

    @property
    def display(self):
        if self.text:
            return self.text
        if self.low is not None and self.high is not None:
            return f"{self.low.normalize():f} – {self.high.normalize():f}"
        if self.high is not None:
            return f"< {self.high.normalize():f}"
        if self.low is not None:
            return f"> {self.low.normalize():f}"
        return ""


class LabPanel(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)
    tests = models.ManyToManyField(LabTest, verbose_name=_("tests"), related_name="panels")
    price = models.DecimalField(_("panel price"), **MONEY, help_text=_("Leave 0 to charge each test separately."))
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("lab panel")
        verbose_name_plural = _("lab panels")
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} · {self.name}"


class LabOrder(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "lab_order"
    PRIORITY = [("routine", _("Routine")), ("urgent", _("Urgent")), ("stat", _("STAT"))]
    STATUS = [
        ("ordered", _("Ordered")),
        ("collected", _("Sample collected")),
        ("received", _("Received in lab")),
        ("in_progress", _("In progress")),
        ("resulted", _("Awaiting verification")),
        ("verified", _("Verified")),
        ("cancelled", _("Cancelled")),
    ]

    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    patient = models.ForeignKey(
        "patients.Patient", verbose_name=_("patient"), on_delete=models.PROTECT, related_name="lab_orders"
    )
    visit = models.ForeignKey(
        "emr.Visit", verbose_name=_("visit"), null=True, blank=True, on_delete=models.PROTECT, related_name="lab_orders"
    )
    doctor = models.ForeignKey(
        "hr.Doctor",
        verbose_name=_("ordering doctor"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="lab_orders",
    )
    external_doctor = models.CharField(_("external doctor"), max_length=120, blank=True)
    priority = models.CharField(_("priority"), max_length=8, choices=PRIORITY, default="routine")
    status = models.CharField(_("status"), max_length=12, choices=STATUS, default="ordered", db_index=True)
    clinical_notes = models.TextField(_("clinical notes"), blank=True)
    fasting = models.BooleanField(_("fasting"), default=False)
    collected_at = models.DateTimeField(_("collected at"), null=True, blank=True)
    collected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    received_at = models.DateTimeField(_("received at"), null=True, blank=True)
    verified_at = models.DateTimeField(_("verified at"), null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("verified by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    cancel_reason = models.CharField(_("cancellation reason"), max_length=200, blank=True)

    class Meta:
        verbose_name = _("lab order")
        verbose_name_plural = _("lab orders")
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["branch", "status", "created_at"])]

    def __str__(self):
        return self.number

    @property
    def is_final(self):
        return self.status in ("verified", "cancelled")

    @property
    def has_critical(self):
        return any(i.flag in ("LL", "HH") for i in self.items.all())


class LabOrderItem(models.Model):
    STATUS = [
        ("pending", _("Pending")),
        ("resulted", _("Resulted")),
        ("verified", _("Verified")),
        ("cancelled", _("Cancelled")),
    ]
    FLAGS = [
        ("", _("Normal")),
        ("L", _("Low")),
        ("H", _("High")),
        ("LL", _("Critical low")),
        ("HH", _("Critical high")),
        ("A", _("Abnormal")),
    ]

    order = models.ForeignKey(LabOrder, on_delete=models.CASCADE, related_name="items")
    test = models.ForeignKey(LabTest, verbose_name=_("test"), on_delete=models.PROTECT, related_name="+")
    panel = models.ForeignKey(LabPanel, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="pending")
    value = models.CharField(_("result"), max_length=120, blank=True)
    numeric_value = models.DecimalField(_("numeric result"), **VALUE)
    flag = models.CharField(_("flag"), max_length=2, choices=FLAGS, blank=True)
    # Unit and range are copied at result time so old reports never change when the catalogue does.
    unit = models.CharField(_("unit"), max_length=30, blank=True)
    reference = models.CharField(_("reference range"), max_length=120, blank=True)
    comment = models.CharField(_("comment"), max_length=255, blank=True)
    price = models.DecimalField(_("price"), **MONEY)
    resulted_at = models.DateTimeField(null=True, blank=True)
    resulted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        verbose_name = _("lab order item")
        verbose_name_plural = _("lab order items")
        ordering = ["order", "test__category", "test__code"]
        constraints = [models.UniqueConstraint(fields=["order", "test"], name="uniq_test_per_order")]

    def __str__(self):
        return f"{self.order.number} · {self.test.code}"

    @property
    def is_abnormal(self):
        return bool(self.flag)

    @property
    def is_critical(self):
        return self.flag in ("LL", "HH")
