from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BilingualNameMixin, BranchModel
from apps.core.numbering import NumberedMixin

MONEY = {"max_digits": 14, "decimal_places": 2, "default": Decimal("0")}
ZERO = Decimal("0")

CATEGORIES = [
    ("consultation", _("Consultation")),
    ("procedure", _("Procedure")),
    ("lab", _("Laboratory")),
    ("radiology", _("Radiology")),
    ("pharmacy", _("Pharmacy")),
    ("other", _("Other")),
]


class ServiceItem(BilingualNameMixin, BaseModel):
    """Billable service that is not already priced by its own module (consultations, procedures, fees)."""

    code = models.CharField(_("code"), max_length=30, unique=True)
    category = models.CharField(_("category"), max_length=14, choices=CATEGORIES, default="procedure", db_index=True)
    price = models.DecimalField(_("price"), **MONEY)
    vat_applicable = models.BooleanField(_("subject to VAT"), default=True)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("service")
        verbose_name_plural = _("services and prices")
        ordering = ["category", "code"]

    def __str__(self):
        return f"{self.code} · {self.name}"


class PriceList(BilingualNameMixin, BaseModel):
    """Overrides list prices; one can be the default, and each insurer may point at its own."""

    is_default = models.BooleanField(_("default list"), default=False)
    valid_from = models.DateField(_("valid from"), null=True, blank=True)
    valid_to = models.DateField(_("valid to"), null=True, blank=True)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("price list")
        verbose_name_plural = _("price lists")
        ordering = ["-is_default", "name_ar"]

    def __str__(self):
        return self.name


class ServicePriceItem(models.Model):
    price_list = models.ForeignKey(PriceList, on_delete=models.CASCADE, related_name="items")
    kind = models.CharField(_("category"), max_length=14, choices=CATEGORIES, default="procedure")
    code = models.CharField(_("code"), max_length=30, help_text=_("Service, test, exam or item code."))
    price = models.DecimalField(_("price"), **MONEY)

    class Meta:
        verbose_name = _("price list entry")
        verbose_name_plural = _("price list entries")
        constraints = [models.UniqueConstraint(fields=["price_list", "kind", "code"], name="uniq_price_entry")]

    def __str__(self):
        return f"{self.code}: {self.price}"


class InsuranceCompany(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)
    payer_id = models.CharField(_("payer ID"), max_length=40, blank=True, help_text=_("ID on the claims platform."))
    vat_number = models.CharField(_("VAT number"), max_length=30, blank=True)
    price_list = models.ForeignKey(
        PriceList, verbose_name=_("price list"), null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    phone = models.CharField(_("phone"), max_length=30, blank=True)
    email = models.EmailField(_("claims email"), blank=True)
    payment_terms_days = models.PositiveSmallIntegerField(_("payment terms (days)"), default=60)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("insurance company")
        verbose_name_plural = _("insurance companies")
        ordering = ["name_ar"]

    def __str__(self):
        return self.name


class InsurancePlan(BaseModel):
    company = models.ForeignKey(
        InsuranceCompany, verbose_name=_("company"), on_delete=models.PROTECT, related_name="plans"
    )
    name = models.CharField(_("plan"), max_length=80)
    coinsurance_percent = models.DecimalField(
        _("patient share %"),
        max_digits=5,
        decimal_places=2,
        default=Decimal("20"),
        help_text=_("Part of each covered service the patient pays."),
    )
    max_patient_share = models.DecimalField(_("patient share cap per invoice"), **MONEY, help_text=_("0 means no cap."))
    annual_limit = models.DecimalField(_("annual limit"), **MONEY, help_text=_("0 means unlimited."))
    preauth_above = models.DecimalField(
        _("pre-authorization above"), **MONEY, help_text=_("Insurer share that needs approval. 0 means never.")
    )
    excluded_categories = models.JSONField(_("not covered"), default=list, blank=True)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("insurance plan")
        verbose_name_plural = _("insurance plans")
        ordering = ["company__name_ar", "name"]

    def __str__(self):
        return f"{self.company} · {self.name}"

    def covers(self, category):
        return category not in (self.excluded_categories or [])


class PatientInsurance(BaseModel):
    patient = models.ForeignKey(
        "patients.Patient", verbose_name=_("patient"), on_delete=models.CASCADE, related_name="policies"
    )
    plan = models.ForeignKey(InsurancePlan, verbose_name=_("plan"), on_delete=models.PROTECT, related_name="members")
    member_no = models.CharField(_("member number"), max_length=40)
    policy_no = models.CharField(_("policy number"), max_length=40, blank=True)
    valid_from = models.DateField(_("valid from"), default=timezone.localdate)
    valid_to = models.DateField(_("valid to"))
    is_primary = models.BooleanField(_("primary"), default=True)

    class Meta:
        verbose_name = _("patient insurance")
        verbose_name_plural = _("patient insurance")
        ordering = ["-is_primary", "-valid_to"]

    def __str__(self):
        return f"{self.plan} · {self.member_no}"

    def is_valid_on(self, day=None):
        day = day or timezone.localdate()
        return self.valid_from <= day <= self.valid_to and self.plan.is_active and self.plan.company.is_active


class PreAuthorization(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "preauth"
    STATUS = [
        ("requested", _("Requested")),
        ("approved", _("Approved")),
        ("rejected", _("Rejected")),
        ("used", _("Used")),
        ("expired", _("Expired")),
    ]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    patient = models.ForeignKey(
        "patients.Patient", verbose_name=_("patient"), on_delete=models.PROTECT, related_name="preauths"
    )
    policy = models.ForeignKey(
        PatientInsurance, verbose_name=_("insurance"), on_delete=models.PROTECT, related_name="preauths"
    )
    visit = models.ForeignKey(
        "emr.Visit", verbose_name=_("visit"), null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    services = models.TextField(_("requested services"))
    diagnosis = models.CharField(_("diagnosis"), max_length=255, blank=True)
    requested_amount = models.DecimalField(_("requested amount"), **MONEY)
    approved_amount = models.DecimalField(_("approved amount"), **MONEY)
    approval_no = models.CharField(_("approval number"), max_length=40, blank=True)
    valid_until = models.DateField(_("valid until"), null=True, blank=True)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="requested", db_index=True)
    decided_at = models.DateTimeField(_("decided at"), null=True, blank=True)
    notes = models.CharField(_("notes"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("pre-authorization")
        verbose_name_plural = _("pre-authorizations")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number

    def usable(self, day=None):
        day = day or timezone.localdate()
        return self.status == "approved" and (self.valid_until is None or self.valid_until >= day)


class Invoice(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "invoice"
    STATUS = [
        ("draft", _("Draft")),
        ("issued", _("Issued")),
        ("partially_paid", _("Partially paid")),
        ("paid", _("Paid")),
        ("cancelled", _("Cancelled")),
    ]
    KINDS = [("cash", _("Cash")), ("insurance", _("Insurance"))]

    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    patient = models.ForeignKey(
        "patients.Patient",
        verbose_name=_("patient"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="invoices",
    )
    customer_name = models.CharField(_("customer"), max_length=120, blank=True)
    visit = models.ForeignKey(
        "emr.Visit", verbose_name=_("visit"), null=True, blank=True, on_delete=models.SET_NULL, related_name="invoices"
    )
    kind = models.CharField(_("type"), max_length=10, choices=KINDS, default="cash", db_index=True)
    policy = models.ForeignKey(
        PatientInsurance,
        verbose_name=_("insurance"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="invoices",
    )
    preauth = models.ForeignKey(
        PreAuthorization,
        verbose_name=_("pre-authorization"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="invoices",
    )
    status = models.CharField(_("status"), max_length=16, choices=STATUS, default="draft", db_index=True)
    issued_at = models.DateTimeField(_("issued at"), null=True, blank=True, db_index=True)
    gross = models.DecimalField(_("gross"), **MONEY)
    discount = models.DecimalField(_("discount"), **MONEY)
    net = models.DecimalField(_("net"), **MONEY)
    vat_amount = models.DecimalField(_("VAT"), **MONEY)
    total = models.DecimalField(_("total"), **MONEY)
    patient_share = models.DecimalField(_("patient share"), **MONEY)
    insurer_share = models.DecimalField(_("insurer share"), **MONEY)
    paid_amount = models.DecimalField(_("paid"), **MONEY)
    refunded_amount = models.DecimalField(_("refunded"), **MONEY)
    discount_reason = models.CharField(_("discount reason"), max_length=255, blank=True)
    discount_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    cancel_reason = models.CharField(_("cancellation reason"), max_length=255, blank=True)
    notes = models.CharField(_("notes"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("invoice")
        verbose_name_plural = _("invoices")
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["branch", "status", "created_at"]), models.Index(fields=["patient", "status"])]

    def __str__(self):
        return self.number

    @property
    def customer(self):
        return self.patient.display_name if self.patient_id else (self.customer_name or _("Walk-in customer"))

    @property
    def balance(self):
        """What the patient still owes. A paid refund lowers both the share and the money kept, so it nets out."""
        return self.patient_share - (self.paid_amount - self.refunded_amount)

    @property
    def refundable(self):
        return self.paid_amount - self.refunded_amount

    @property
    def is_editable(self):
        return self.status == "draft"


class ChargeItem(BranchModel):
    """A billable event. Raised automatically by clinical modules or by hand; becomes an invoice line."""

    STATUS = [("pending", _("Not invoiced")), ("billed", _("Invoiced")), ("cancelled", _("Cancelled"))]
    patient = models.ForeignKey(
        "patients.Patient",
        verbose_name=_("patient"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="charges",
    )
    visit = models.ForeignKey(
        "emr.Visit", verbose_name=_("visit"), null=True, blank=True, on_delete=models.SET_NULL, related_name="charges"
    )
    invoice = models.ForeignKey(
        Invoice, verbose_name=_("invoice"), null=True, blank=True, on_delete=models.SET_NULL, related_name="lines"
    )
    doctor = models.ForeignKey(
        "hr.Doctor", verbose_name=_("doctor"), null=True, blank=True, on_delete=models.SET_NULL, related_name="charges"
    )
    category = models.CharField(_("category"), max_length=14, choices=CATEGORIES, db_index=True)
    code = models.CharField(_("code"), max_length=30)
    description = models.CharField(_("description"), max_length=200)
    source_type = models.CharField(max_length=40, blank=True)
    source_id = models.PositiveBigIntegerField(null=True, blank=True)
    quantity = models.DecimalField(_("qty"), max_digits=10, decimal_places=3, default=Decimal("1"))
    list_price = models.DecimalField(_("list price"), **MONEY)
    vat_applicable = models.BooleanField(_("subject to VAT"), default=True)
    unit_price = models.DecimalField(_("price"), **MONEY)
    discount = models.DecimalField(_("discount"), **MONEY)
    vat_rate = models.DecimalField(_("VAT %"), max_digits=5, decimal_places=2, default=ZERO)
    vat_amount = models.DecimalField(_("VAT"), **MONEY)
    patient_amount = models.DecimalField(_("patient"), **MONEY)
    insurer_amount = models.DecimalField(_("insurer"), **MONEY)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="pending", db_index=True)

    class Meta:
        verbose_name = _("charge")
        verbose_name_plural = _("charges")
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["source_type", "source_id"]), models.Index(fields=["patient", "status"])]

    def __str__(self):
        return self.description

    @property
    def gross(self):
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))

    @property
    def net(self):
        return self.gross - self.discount

    @property
    def total(self):
        return self.net + self.vat_amount


class CashierShift(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "shift"
    STATUS = [("open", _("Open")), ("closed", _("Closed"))]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    cashier = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("cashier"), on_delete=models.PROTECT, related_name="shifts"
    )
    opened_at = models.DateTimeField(_("opened at"), default=timezone.now)
    closed_at = models.DateTimeField(_("closed at"), null=True, blank=True)
    opening_float = models.DecimalField(_("opening float"), **MONEY)
    expected_cash = models.DecimalField(_("expected cash"), **MONEY)
    counted_cash = models.DecimalField(_("counted cash"), **MONEY)
    difference = models.DecimalField(_("difference"), **MONEY)
    status = models.CharField(_("status"), max_length=6, choices=STATUS, default="open", db_index=True)
    notes = models.CharField(_("notes"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("cashier shift")
        verbose_name_plural = _("cashier shifts")
        ordering = ["-opened_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["cashier"], condition=models.Q(status="open"), name="one_open_shift_per_cashier"
            )
        ]

    def __str__(self):
        return self.number


PAYMENT_METHODS = [
    ("cash", _("Cash")),
    ("card", _("Card (mada / credit)")),
    ("transfer", _("Bank transfer")),
    ("wallet", _("Digital wallet")),
]


class Payment(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "payment"
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    invoice = models.ForeignKey(Invoice, verbose_name=_("invoice"), on_delete=models.PROTECT, related_name="payments")
    shift = models.ForeignKey(
        CashierShift, verbose_name=_("shift"), null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )
    method = models.CharField(_("method"), max_length=10, choices=PAYMENT_METHODS, default="cash")
    amount = models.DecimalField(_("amount"), **MONEY)
    reference = models.CharField(_("reference"), max_length=60, blank=True)

    class Meta:
        verbose_name = _("payment")
        verbose_name_plural = _("payments")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number


class Refund(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "refund"
    STATUS = [
        ("requested", _("Requested")),
        ("approved", _("Approved")),
        ("paid", _("Paid")),
        ("rejected", _("Rejected")),
    ]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    invoice = models.ForeignKey(Invoice, verbose_name=_("invoice"), on_delete=models.PROTECT, related_name="refunds")
    amount = models.DecimalField(_("amount"), **MONEY)
    method = models.CharField(_("method"), max_length=10, choices=PAYMENT_METHODS, default="cash")
    reason = models.CharField(_("reason"), max_length=255)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="requested", db_index=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("approved by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    approved_at = models.DateTimeField(_("approved at"), null=True, blank=True)
    shift = models.ForeignKey(
        CashierShift, verbose_name=_("shift"), null=True, blank=True, on_delete=models.PROTECT, related_name="refunds"
    )
    paid_at = models.DateTimeField(_("paid at"), null=True, blank=True)

    class Meta:
        verbose_name = _("refund")
        verbose_name_plural = _("refunds")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number


class Claim(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "claim"
    STATUS = [
        ("draft", _("Draft")),
        ("submitted", _("Submitted")),
        ("responded", _("Responded")),
        ("partially_paid", _("Partially paid")),
        ("paid", _("Paid")),
    ]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    company = models.ForeignKey(
        InsuranceCompany, verbose_name=_("company"), on_delete=models.PROTECT, related_name="claims"
    )
    period_from = models.DateField(_("from"))
    period_to = models.DateField(_("to"))
    status = models.CharField(_("status"), max_length=16, choices=STATUS, default="draft", db_index=True)
    claimed_amount = models.DecimalField(_("claimed"), **MONEY)
    approved_amount = models.DecimalField(_("approved"), **MONEY)
    paid_amount = models.DecimalField(_("paid"), **MONEY)
    submitted_at = models.DateTimeField(_("submitted at"), null=True, blank=True)
    payment_reference = models.CharField(_("payment reference"), max_length=60, blank=True)

    class Meta:
        verbose_name = _("insurance claim")
        verbose_name_plural = _("insurance claims")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number

    @property
    def rejected_amount(self):
        return self.claimed_amount - self.approved_amount if self.status != "draft" else ZERO


class ClaimLine(models.Model):
    STATUS = [
        ("pending", _("Pending")),
        ("approved", _("Approved")),
        ("partial", _("Partly approved")),
        ("rejected", _("Rejected")),
    ]
    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="lines")
    invoice = models.OneToOneField(
        Invoice, verbose_name=_("invoice"), on_delete=models.PROTECT, related_name="claim_line"
    )
    claimed_amount = models.DecimalField(_("claimed"), **MONEY)
    approved_amount = models.DecimalField(_("approved"), **MONEY)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="pending")
    rejection_reason = models.CharField(_("rejection reason"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("claim line")
        verbose_name_plural = _("claim lines")
        ordering = ["pk"]
