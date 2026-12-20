from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BilingualNameMixin, BranchModel
from apps.core.numbering import NumberedMixin

MONEY = {"max_digits": 12, "decimal_places": 2, "default": Decimal("0")}
CENT = Decimal("0.01")


class AssetCategory(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)
    useful_life_months = models.PositiveSmallIntegerField(_("useful life (months)"), default=60)
    maintenance_interval_days = models.PositiveSmallIntegerField(
        _("maintenance every (days)"), default=0, help_text=_("0 means no preventive maintenance.")
    )

    class Meta:
        verbose_name = _("asset category")
        verbose_name_plural = _("asset categories")
        ordering = ["code"]


class Asset(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "asset"
    STATUS = [
        ("active", _("In service")),
        ("maintenance", _("Under maintenance")),
        ("out_of_order", _("Out of order")),
        ("disposed", _("Disposed")),
    ]

    number = models.CharField(_("asset number"), max_length=30, unique=True, editable=False)
    name_ar = models.CharField(_("name (Arabic)"), max_length=200)
    name_en = models.CharField(_("name (English)"), max_length=200, blank=True)
    category = models.ForeignKey(
        AssetCategory, verbose_name=_("category"), on_delete=models.PROTECT, related_name="assets"
    )
    clinic = models.ForeignKey(
        "core.Clinic",
        verbose_name=_("location"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assets",
    )
    custodian = models.ForeignKey(
        "hr.Employee", verbose_name=_("custodian"), null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    serial_no = models.CharField(_("serial number"), max_length=80, blank=True, db_index=True)
    manufacturer = models.CharField(_("manufacturer"), max_length=120, blank=True)
    model_name = models.CharField(_("model"), max_length=120, blank=True)
    supplier = models.ForeignKey(
        "inventory.Supplier",
        verbose_name=_("supplier"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assets",
    )
    purchase_date = models.DateField(_("purchase date"), default=timezone.localdate)
    in_service_date = models.DateField(_("in service from"), default=timezone.localdate)
    cost = models.DecimalField(_("cost"), max_digits=12, decimal_places=2)
    salvage_value = models.DecimalField(_("salvage value"), **MONEY)
    useful_life_months = models.PositiveSmallIntegerField(_("useful life (months)"))
    warranty_until = models.DateField(_("warranty until"), null=True, blank=True)
    maintenance_interval_days = models.PositiveSmallIntegerField(_("maintenance every (days)"), default=0)
    last_maintenance = models.DateField(_("last maintenance"), null=True, blank=True)
    next_maintenance = models.DateField(_("next maintenance"), null=True, blank=True, db_index=True)
    status = models.CharField(_("status"), max_length=14, choices=STATUS, default="active", db_index=True)
    accumulated_depreciation = models.DecimalField(_("accumulated depreciation"), **MONEY)
    acquisition_entry = models.ForeignKey(
        "finance.JournalEntry",
        verbose_name=_("acquisition entry"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    disposed_on = models.DateField(_("disposed on"), null=True, blank=True)
    disposal_proceeds = models.DecimalField(_("disposal proceeds"), **MONEY)
    disposal_reason = models.CharField(_("disposal reason"), max_length=255, blank=True)
    disposal_entry = models.ForeignKey(
        "finance.JournalEntry",
        verbose_name=_("disposal entry"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    notes = models.TextField(_("notes"), blank=True)

    class Meta:
        verbose_name = _("asset")
        verbose_name_plural = _("assets")
        ordering = ["number"]
        indexes = [models.Index(fields=["branch", "status"])]

    def __str__(self):
        return f"{self.number} · {self.name}"

    @property
    def name(self):
        from django.utils.translation import get_language

        return self.name_en if get_language() == "en" and self.name_en else self.name_ar

    @property
    def depreciable(self):
        return max(self.cost - self.salvage_value, Decimal("0"))

    @property
    def monthly_depreciation(self):
        if not self.useful_life_months:
            return Decimal("0")
        return (self.depreciable / self.useful_life_months).quantize(CENT, rounding=ROUND_HALF_UP)

    @property
    def book_value(self):
        return self.cost - self.accumulated_depreciation

    @property
    def fully_depreciated(self):
        return self.accumulated_depreciation >= self.depreciable

    @property
    def under_warranty(self):
        return bool(self.warranty_until and self.warranty_until >= timezone.localdate())


class DepreciationEntry(BaseModel):
    asset = models.ForeignKey(Asset, verbose_name=_("asset"), on_delete=models.PROTECT, related_name="depreciation")
    year = models.PositiveSmallIntegerField(_("year"))
    month = models.PositiveSmallIntegerField(_("month"))
    amount = models.DecimalField(_("amount"), max_digits=12, decimal_places=2)
    entry = models.ForeignKey(
        "finance.JournalEntry",
        verbose_name=_("journal entry"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = _("depreciation entry")
        verbose_name_plural = _("depreciation entries")
        ordering = ["-year", "-month", "asset__number"]
        constraints = [models.UniqueConstraint(fields=["asset", "year", "month"], name="depreciation_once_per_month")]

    def __str__(self):
        return f"{self.asset.number} · {self.period}"

    @property
    def period(self):
        return f"{self.year}-{self.month:02d}"


class MaintenanceTicket(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "ticket"
    KINDS = [("preventive", _("Preventive")), ("corrective", _("Repair")), ("calibration", _("Calibration"))]
    PRIORITIES = [("low", _("Low")), ("normal", _("Normal")), ("high", _("High")), ("urgent", _("Urgent"))]
    STATUS = [
        ("open", _("Open")),
        ("in_progress", _("In progress")),
        ("done", _("Done")),
        ("cancelled", _("Cancelled")),
    ]
    PAID_FROM = [("", _("Not paid yet")), ("AP", _("Supplier account")), ("CASH", _("Cash")), ("BANK", _("Bank"))]

    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    asset = models.ForeignKey(Asset, verbose_name=_("asset"), on_delete=models.PROTECT, related_name="tickets")
    kind = models.CharField(_("type"), max_length=12, choices=KINDS, default="corrective")
    priority = models.CharField(_("priority"), max_length=8, choices=PRIORITIES, default="normal")
    status = models.CharField(_("status"), max_length=12, choices=STATUS, default="open", db_index=True)
    description = models.TextField(_("problem or task"))
    scheduled_for = models.DateField(_("scheduled for"), null=True, blank=True)
    takes_out_of_service = models.BooleanField(_("asset out of service"), default=False)
    assigned_to = models.CharField(_("technician or company"), max_length=150, blank=True)
    vendor = models.ForeignKey(
        "inventory.Supplier",
        verbose_name=_("vendor"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    started_at = models.DateTimeField(_("started at"), null=True, blank=True)
    completed_at = models.DateTimeField(_("completed at"), null=True, blank=True)
    resolution = models.TextField(_("work done"), blank=True)
    cost = models.DecimalField(_("cost"), **MONEY)
    paid_from = models.CharField(_("paid from"), max_length=4, choices=PAID_FROM, blank=True)
    entry = models.ForeignKey(
        "finance.JournalEntry",
        verbose_name=_("journal entry"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("reported by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = _("maintenance ticket")
        verbose_name_plural = _("maintenance tickets")
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["asset", "status"])]

    def __str__(self):
        return self.number

    @property
    def is_open(self):
        return self.status in {"open", "in_progress"}

    @property
    def downtime_hours(self):
        if self.takes_out_of_service and self.started_at and self.completed_at:
            return round((self.completed_at - self.started_at).total_seconds() / 3600, 1)
        return None
