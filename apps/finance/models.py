from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BilingualNameMixin, BranchModel
from apps.core.numbering import NumberedMixin

MONEY = {"max_digits": 16, "decimal_places": 2, "default": Decimal("0")}

ACCOUNT_TYPES = [
    ("asset", _("Asset")),
    ("liability", _("Liability")),
    ("equity", _("Equity")),
    ("revenue", _("Revenue")),
    ("expense", _("Expense")),
]
DEBIT_NORMAL = {"asset", "expense"}


class Account(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)
    type = models.CharField(_("type"), max_length=10, choices=ACCOUNT_TYPES, db_index=True)
    parent = models.ForeignKey(
        "self", verbose_name=_("parent"), null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    is_postable = models.BooleanField(
        _("accepts entries"), default=True, help_text=_("Group accounts only total their children.")
    )
    system_key = models.CharField(
        _("system role"),
        max_length=30,
        unique=True,
        null=True,
        blank=True,
        help_text=_("Used by automatic entries, e.g. CASH or VAT_OUTPUT."),
    )
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("account")
        verbose_name_plural = _("chart of accounts")
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} · {self.name}"

    @property
    def level(self):
        """Depth from the code convention 1 / 11 / 1101 / 110101."""
        return {1: 0, 2: 1, 3: 2, 4: 2}.get(len(self.code), 3)

    @property
    def debit_normal(self):
        return self.type in DEBIT_NORMAL

    def save(self, *args, **kwargs):
        if not self.system_key:
            self.system_key = None
        super().save(*args, **kwargs)


class CostCenter(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)
    branch = models.ForeignKey(
        "core.Branch", verbose_name=_("branch"), null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    clinic = models.ForeignKey(
        "core.Clinic", verbose_name=_("clinic"), null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("cost center")
        verbose_name_plural = _("cost centers")
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} · {self.name}"


class FiscalPeriod(models.Model):
    STATUS = [("open", _("Open")), ("closed", _("Closed"))]
    year = models.PositiveSmallIntegerField(_("year"))
    month = models.PositiveSmallIntegerField(_("month"))
    status = models.CharField(_("status"), max_length=6, choices=STATUS, default="open", db_index=True)
    closed_at = models.DateTimeField(_("closed at"), null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("closed by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = _("fiscal period")
        verbose_name_plural = _("fiscal periods")
        ordering = ["-year", "-month"]
        constraints = [models.UniqueConstraint(fields=["year", "month"], name="uniq_period")]

    def __str__(self):
        return f"{self.year}-{self.month:02d}"

    @classmethod
    def for_date(cls, day):
        period, _ = cls.objects.get_or_create(year=day.year, month=day.month)
        return period


class JournalEntry(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "journal"
    STATUS = [("draft", _("Draft")), ("posted", _("Posted")), ("reversed", _("Reversed"))]
    KINDS = [("manual", _("Manual")), ("auto", _("Automatic")), ("voucher", _("Voucher")), ("closing", _("Closing"))]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    date = models.DateField(_("date"), default=timezone.localdate, db_index=True)
    description = models.CharField(_("description"), max_length=255)
    kind = models.CharField(_("type"), max_length=8, choices=KINDS, default="manual", db_index=True)
    status = models.CharField(_("status"), max_length=8, choices=STATUS, default="draft", db_index=True)
    source_type = models.CharField(_("source"), max_length=40, blank=True, db_index=True)
    source_id = models.PositiveBigIntegerField(null=True, blank=True)
    reference = models.CharField(_("reference"), max_length=60, blank=True, db_index=True)
    reversal_of = models.OneToOneField(
        "self", verbose_name=_("reverses"), null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    posted_at = models.DateTimeField(_("posted at"), null=True, blank=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("posted by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    total = models.DecimalField(_("amount"), **MONEY)

    class Meta:
        verbose_name = _("journal entry")
        verbose_name_plural = _("journal entries")
        ordering = ["-date", "-pk"]
        indexes = [models.Index(fields=["source_type", "source_id"]), models.Index(fields=["branch", "date"])]

    def __str__(self):
        return self.number


class JournalLine(models.Model):
    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name="lines")
    account = models.ForeignKey(Account, verbose_name=_("account"), on_delete=models.PROTECT, related_name="lines")
    cost_center = models.ForeignKey(
        CostCenter, verbose_name=_("cost center"), null=True, blank=True, on_delete=models.PROTECT, related_name="lines"
    )
    description = models.CharField(_("description"), max_length=255, blank=True)
    debit = models.DecimalField(_("debit"), **MONEY)
    credit = models.DecimalField(_("credit"), **MONEY)

    class Meta:
        verbose_name = _("journal line")
        verbose_name_plural = _("journal lines")
        ordering = ["pk"]
        indexes = [models.Index(fields=["account", "entry"])]
        constraints = [
            models.CheckConstraint(condition=models.Q(debit__gte=0, credit__gte=0), name="line_not_negative"),
        ]

    def __str__(self):
        return f"{self.account} {self.debit or -self.credit}"


class Voucher(NumberedMixin, BranchModel):
    """Receipt or payment voucher for money that does not come from a patient invoice or supplier bill."""

    NUMBER_DOC_TYPE = "voucher"
    KINDS = [("receipt", _("Receipt voucher")), ("payment", _("Payment voucher"))]
    STATUS = [("draft", _("Draft")), ("posted", _("Posted")), ("cancelled", _("Cancelled"))]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    kind = models.CharField(_("type"), max_length=8, choices=KINDS, default="payment", db_index=True)
    date = models.DateField(_("date"), default=timezone.localdate)
    party = models.CharField(_("received from / paid to"), max_length=150)
    amount = models.DecimalField(_("amount"), **MONEY)
    cash_account = models.ForeignKey(
        Account, verbose_name=_("cash or bank account"), on_delete=models.PROTECT, related_name="+"
    )
    counter_account = models.ForeignKey(
        Account, verbose_name=_("against account"), on_delete=models.PROTECT, related_name="+"
    )
    cost_center = models.ForeignKey(
        CostCenter, verbose_name=_("cost center"), null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reference = models.CharField(_("reference"), max_length=60, blank=True)
    description = models.CharField(_("description"), max_length=255)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="draft", db_index=True)
    entry = models.OneToOneField(JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="voucher")

    class Meta:
        verbose_name = _("voucher")
        verbose_name_plural = _("vouchers")
        ordering = ["-date", "-pk"]

    def __str__(self):
        return self.number
