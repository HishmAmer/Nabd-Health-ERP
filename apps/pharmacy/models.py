from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BranchModel
from apps.core.numbering import NumberedMixin

MONEY = {"max_digits": 14, "decimal_places": 2, "default": Decimal("0")}
QTY = {"max_digits": 12, "decimal_places": 3}


class DrugInteraction(BaseModel):
    """Interactions are recorded between generic names so every brand of a drug is covered."""

    SEVERITY = [
        ("minor", _("Minor")),
        ("moderate", _("Moderate")),
        ("major", _("Major")),
        ("contraindicated", _("Contraindicated")),
    ]
    drug_a = models.CharField(_("generic A"), max_length=150, db_index=True)
    drug_b = models.CharField(_("generic B"), max_length=150, db_index=True)
    severity = models.CharField(_("severity"), max_length=16, choices=SEVERITY, default="moderate")
    description = models.TextField(_("effect and advice"))

    class Meta:
        verbose_name = _("drug interaction")
        verbose_name_plural = _("drug interactions")
        ordering = ["drug_a", "drug_b"]

    def __str__(self):
        return f"{self.drug_a} ↔ {self.drug_b}"

    def save(self, *args, **kwargs):
        self.drug_a, self.drug_b = sorted([self.drug_a.strip().lower(), self.drug_b.strip().lower()])
        super().save(*args, **kwargs)


class Dispense(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "dispense"
    KINDS = [("prescription", _("Prescription")), ("otc", _("Over the counter"))]
    STATUS = [
        ("completed", _("Completed")),
        ("partially_returned", _("Partially returned")),
        ("returned", _("Returned")),
    ]

    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    kind = models.CharField(_("type"), max_length=12, choices=KINDS, default="prescription", db_index=True)
    prescription = models.ForeignKey(
        "emr.Prescription",
        verbose_name=_("prescription"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="dispenses",
    )
    patient = models.ForeignKey(
        "patients.Patient",
        verbose_name=_("patient"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="dispenses",
    )
    customer_name = models.CharField(_("customer"), max_length=120, blank=True)
    warehouse = models.ForeignKey(
        "inventory.Warehouse", verbose_name=_("pharmacy"), on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(_("status"), max_length=20, choices=STATUS, default="completed")
    subtotal = models.DecimalField(_("subtotal"), **MONEY)
    vat_amount = models.DecimalField(_("VAT"), **MONEY)
    total = models.DecimalField(_("total"), **MONEY)
    witness = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("witness"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    notes = models.CharField(_("notes"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("dispense")
        verbose_name_plural = _("dispenses")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number

    @property
    def customer(self):
        return self.patient.display_name if self.patient else (self.customer_name or "—")


class DispenseLine(models.Model):
    """One line per batch issued, so returns go back to the exact batch."""

    dispense = models.ForeignKey(Dispense, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey("inventory.Item", verbose_name=_("item"), on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey(
        "inventory.StockBatch", verbose_name=_("batch"), on_delete=models.PROTECT, related_name="+"
    )
    prescription_item = models.ForeignKey(
        "emr.PrescriptionItem", null=True, blank=True, on_delete=models.PROTECT, related_name="dispense_lines"
    )
    quantity = models.DecimalField(_("quantity"), **QTY)
    unit_price = models.DecimalField(_("unit price"), **MONEY)
    unit_cost = models.DecimalField(_("unit cost"), max_digits=14, decimal_places=4, default=Decimal("0"))
    vat_rate = models.DecimalField(_("VAT %"), max_digits=5, decimal_places=2, default=Decimal("0"))
    returned_quantity = models.DecimalField(_("returned"), max_digits=12, decimal_places=3, default=Decimal("0"))

    class Meta:
        verbose_name = _("dispense line")
        verbose_name_plural = _("dispense lines")

    @property
    def line_total(self):
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))

    @property
    def returnable(self):
        return self.quantity - self.returned_quantity


class PharmacyReturn(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "pharmacy_return"
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    dispense = models.ForeignKey(Dispense, verbose_name=_("dispense"), on_delete=models.PROTECT, related_name="returns")
    reason = models.CharField(_("reason"), max_length=255)
    total = models.DecimalField(_("refund amount"), **MONEY)

    class Meta:
        verbose_name = _("pharmacy return")
        verbose_name_plural = _("pharmacy returns")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number


class PharmacyReturnLine(models.Model):
    pharmacy_return = models.ForeignKey(PharmacyReturn, on_delete=models.CASCADE, related_name="lines")
    dispense_line = models.ForeignKey(DispenseLine, on_delete=models.PROTECT, related_name="return_lines")
    quantity = models.DecimalField(_("quantity"), **QTY)

    class Meta:
        verbose_name = _("return line")
        verbose_name_plural = _("return lines")


class ControlledDrugEntry(models.Model):
    """Running register for controlled drugs; one row per movement with the balance after it."""

    KINDS = [("in", _("Received")), ("out", _("Dispensed")), ("return", _("Returned")), ("adjustment", _("Adjustment"))]
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    item = models.ForeignKey("inventory.Item", verbose_name=_("drug"), on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey(
        "inventory.StockBatch", verbose_name=_("batch"), null=True, on_delete=models.PROTECT, related_name="+"
    )
    kind = models.CharField(_("movement"), max_length=12, choices=KINDS)
    quantity = models.DecimalField(_("quantity"), **QTY)
    balance_after = models.DecimalField(_("balance after"), **QTY)
    patient = models.ForeignKey(
        "patients.Patient", verbose_name=_("patient"), null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    prescriber = models.ForeignKey(
        "hr.Doctor", verbose_name=_("prescriber"), null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reference = models.CharField(_("reference"), max_length=40)
    created_at = models.DateTimeField(_("time"), default=timezone.now, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("pharmacist"), null=True, on_delete=models.SET_NULL, related_name="+"
    )
    witness = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("witness"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = _("controlled drug entry")
        verbose_name_plural = _("controlled drug register")
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.item} {self.quantity}"
