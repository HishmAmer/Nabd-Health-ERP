from decimal import Decimal

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BilingualNameMixin, BranchModel
from apps.core.numbering import NumberedMixin

QTY = {"max_digits": 14, "decimal_places": 3, "default": Decimal("0")}
MONEY = {"max_digits": 14, "decimal_places": 2, "default": Decimal("0")}
COST = {"max_digits": 14, "decimal_places": 4, "default": Decimal("0")}


class UnitOfMeasure(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=12, unique=True)

    class Meta:
        verbose_name = _("unit of measure")
        verbose_name_plural = _("units of measure")
        ordering = ["code"]


class ItemCategory(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)
    parent = models.ForeignKey(
        "self", verbose_name=_("parent"), null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )

    class Meta:
        verbose_name = _("item category")
        verbose_name_plural = _("item categories")
        ordering = ["code"]


class Item(BilingualNameMixin, BaseModel):
    KINDS = [("medical", _("Medical")), ("non_medical", _("Non-medical"))]
    FORMS = [
        ("tablet", _("Tablet")),
        ("capsule", _("Capsule")),
        ("syrup", _("Syrup")),
        ("injection", _("Injection")),
        ("cream", _("Cream")),
        ("drops", _("Drops")),
        ("inhaler", _("Inhaler")),
        ("suppository", _("Suppository")),
        ("sachet", _("Sachet")),
        ("other", _("Other")),
    ]

    sku = models.CharField(_("item code"), max_length=40, unique=True)
    barcode = models.CharField(_("barcode"), max_length=60, blank=True, db_index=True)
    category = models.ForeignKey(
        ItemCategory, verbose_name=_("category"), null=True, blank=True, on_delete=models.PROTECT, related_name="items"
    )
    kind = models.CharField(_("type"), max_length=12, choices=KINDS, default="medical")
    is_drug = models.BooleanField(_("drug"), default=False, db_index=True)
    generic_name = models.CharField(_("generic name"), max_length=150, blank=True, db_index=True)
    strength = models.CharField(_("strength"), max_length=60, blank=True)
    dosage_form = models.CharField(_("dosage form"), max_length=12, choices=FORMS, blank=True)
    allergy_class = models.CharField(
        _("allergy class"),
        max_length=80,
        blank=True,
        help_text=_("Drug class used for allergy checks, e.g. Penicillin, NSAID."),
    )
    is_controlled = models.BooleanField(_("controlled drug"), default=False)
    otc_allowed = models.BooleanField(_("sold without prescription"), default=False)
    unit = models.ForeignKey(UnitOfMeasure, verbose_name=_("base unit"), on_delete=models.PROTECT, related_name="+")
    purchase_unit = models.ForeignKey(
        UnitOfMeasure,
        verbose_name=_("purchase unit"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    purchase_factor = models.DecimalField(
        _("base units per purchase unit"), max_digits=10, decimal_places=3, default=Decimal("1")
    )
    reorder_level = models.DecimalField(_("reorder level"), **QTY)
    sale_price = models.DecimalField(_("sale price"), **MONEY)
    avg_cost = models.DecimalField(_("average cost"), **COST)
    vat_applicable = models.BooleanField(_("subject to VAT"), default=False)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("item")
        verbose_name_plural = _("items")
        ordering = ["name_ar"]
        indexes = [models.Index(fields=["is_drug", "is_active"])]

    def __str__(self):
        extra = f" {self.strength}" if self.strength else ""
        return f"{self.name}{extra}"


class Warehouse(BilingualNameMixin, BranchModel):
    KINDS = [("main", _("Main store")), ("pharmacy", _("Pharmacy")), ("department", _("Department store"))]
    code = models.CharField(_("code"), max_length=20)
    kind = models.CharField(_("type"), max_length=12, choices=KINDS, default="main")
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("warehouse")
        verbose_name_plural = _("warehouses")
        ordering = ["branch", "code"]
        constraints = [models.UniqueConstraint(fields=["branch", "code"], name="uniq_warehouse_code")]


class StockBatch(models.Model):
    item = models.ForeignKey(Item, verbose_name=_("item"), on_delete=models.PROTECT, related_name="batches")
    warehouse = models.ForeignKey(
        Warehouse, verbose_name=_("warehouse"), on_delete=models.PROTECT, related_name="batches"
    )
    batch_no = models.CharField(_("batch"), max_length=40)
    expiry_date = models.DateField(_("expiry date"), null=True, blank=True, db_index=True)
    quantity = models.DecimalField(_("quantity"), **QTY)
    unit_cost = models.DecimalField(_("unit cost"), **COST)
    received_at = models.DateTimeField(_("received at"), default=timezone.now)

    class Meta:
        verbose_name = _("stock batch")
        verbose_name_plural = _("stock batches")
        ordering = ["expiry_date", "received_at"]
        constraints = [
            models.UniqueConstraint(fields=["item", "warehouse", "batch_no"], name="uniq_batch_per_warehouse"),
            models.CheckConstraint(condition=models.Q(quantity__gte=0), name="batch_qty_not_negative"),
        ]
        indexes = [models.Index(fields=["item", "warehouse", "expiry_date"])]

    def __str__(self):
        return f"{self.item} · {self.batch_no}"

    @property
    def days_to_expiry(self):
        return (self.expiry_date - timezone.localdate()).days if self.expiry_date else None


class StockMove(models.Model):
    KINDS = [
        ("receipt", _("Receipt")),
        ("issue", _("Issue")),
        ("dispense", _("Dispense")),
        ("return", _("Return")),
        ("transfer_in", _("Transfer in")),
        ("transfer_out", _("Transfer out")),
        ("adjustment", _("Adjustment")),
    ]
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    item = models.ForeignKey(Item, verbose_name=_("item"), on_delete=models.PROTECT, related_name="moves")
    warehouse = models.ForeignKey(
        Warehouse, verbose_name=_("warehouse"), on_delete=models.PROTECT, related_name="moves"
    )
    batch = models.ForeignKey(
        StockBatch, verbose_name=_("batch"), null=True, on_delete=models.PROTECT, related_name="moves"
    )
    kind = models.CharField(_("type"), max_length=14, choices=KINDS, db_index=True)
    quantity = models.DecimalField(
        _("quantity"), max_digits=14, decimal_places=3, help_text=_("Positive in, negative out, in base units.")
    )
    unit_cost = models.DecimalField(_("unit cost"), **COST)
    reference = models.CharField(_("reference"), max_length=60, blank=True, db_index=True)
    created_at = models.DateTimeField(_("time"), default=timezone.now, db_index=True)
    created_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = _("stock movement")
        verbose_name_plural = _("stock movements")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} {self.item} {self.quantity}"

    @property
    def value(self):
        return (self.quantity * self.unit_cost).quantize(Decimal("0.01"))


class Supplier(BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)
    name = models.CharField(_("name"), max_length=200)
    vat_number = models.CharField(_("VAT number"), max_length=30, blank=True)
    contact_person = models.CharField(_("contact person"), max_length=120, blank=True)
    phone = models.CharField(_("phone"), max_length=30, blank=True)
    email = models.EmailField(_("email"), blank=True)
    address = models.CharField(_("address"), max_length=255, blank=True)
    payment_terms_days = models.PositiveSmallIntegerField(_("payment terms (days)"), default=30)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("supplier")
        verbose_name_plural = _("suppliers")
        ordering = ["name"]

    def __str__(self):
        return self.name


class PurchaseRequest(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "purchase_request"
    STATUS = [
        ("draft", _("Draft")),
        ("submitted", _("Submitted")),
        ("approved", _("Approved")),
        ("rejected", _("Rejected")),
        ("ordered", _("Ordered")),
    ]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    warehouse = models.ForeignKey(Warehouse, verbose_name=_("for warehouse"), on_delete=models.PROTECT)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="draft", db_index=True)
    needed_by = models.DateField(_("needed by"), null=True, blank=True)
    notes = models.TextField(_("notes"), blank=True)
    approved_by = models.ForeignKey(
        "accounts.User",
        verbose_name=_("approved by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    approved_at = models.DateTimeField(_("approved at"), null=True, blank=True)

    class Meta:
        verbose_name = _("purchase request")
        verbose_name_plural = _("purchase requests")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number


class PurchaseRequestLine(models.Model):
    request = models.ForeignKey(PurchaseRequest, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(Item, verbose_name=_("item"), on_delete=models.PROTECT)
    quantity = models.DecimalField(_("quantity"), max_digits=12, decimal_places=3)
    notes = models.CharField(_("notes"), max_length=200, blank=True)

    class Meta:
        verbose_name = _("request line")
        verbose_name_plural = _("request lines")


class PurchaseOrder(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "purchase_order"
    STATUS = [
        ("draft", _("Draft")),
        ("approved", _("Approved")),
        ("partially_received", _("Partially received")),
        ("received", _("Received")),
        ("cancelled", _("Cancelled")),
    ]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    supplier = models.ForeignKey(
        Supplier, verbose_name=_("supplier"), on_delete=models.PROTECT, related_name="purchase_orders"
    )
    warehouse = models.ForeignKey(Warehouse, verbose_name=_("deliver to"), on_delete=models.PROTECT)
    request = models.ForeignKey(
        PurchaseRequest,
        verbose_name=_("purchase request"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="orders",
    )
    status = models.CharField(_("status"), max_length=20, choices=STATUS, default="draft", db_index=True)
    order_date = models.DateField(_("order date"), default=timezone.localdate)
    expected_date = models.DateField(_("expected delivery"), null=True, blank=True)
    notes = models.TextField(_("notes"), blank=True)
    subtotal = models.DecimalField(_("subtotal"), **MONEY)
    vat_amount = models.DecimalField(_("VAT"), **MONEY)
    total = models.DecimalField(_("total"), **MONEY)
    approved_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = _("purchase order")
        verbose_name_plural = _("purchase orders")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number


class PurchaseOrderLine(models.Model):
    order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(Item, verbose_name=_("item"), on_delete=models.PROTECT)
    quantity = models.DecimalField(_("quantity (purchase unit)"), max_digits=12, decimal_places=3)
    factor = models.DecimalField(
        _("base units per purchase unit"), max_digits=10, decimal_places=3, default=Decimal("1")
    )
    unit_price = models.DecimalField(_("unit price"), **MONEY)
    vat_rate = models.DecimalField(_("VAT %"), max_digits=5, decimal_places=2, default=Decimal("0"))
    received_quantity = models.DecimalField(_("received"), **QTY)

    class Meta:
        verbose_name = _("order line")
        verbose_name_plural = _("order lines")

    @property
    def line_total(self):
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))

    @property
    def remaining(self):
        return self.quantity - self.received_quantity


class GoodsReceipt(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "grn"
    STATUS = [("draft", _("Draft")), ("posted", _("Posted"))]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    order = models.ForeignKey(
        PurchaseOrder, verbose_name=_("purchase order"), on_delete=models.PROTECT, related_name="receipts"
    )
    supplier_reference = models.CharField(_("supplier delivery note"), max_length=60, blank=True)
    received_date = models.DateField(_("received on"), default=timezone.localdate)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="draft")
    total = models.DecimalField(_("total"), **MONEY)

    class Meta:
        verbose_name = _("goods receipt")
        verbose_name_plural = _("goods receipts")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number


class GoodsReceiptLine(models.Model):
    receipt = models.ForeignKey(GoodsReceipt, on_delete=models.CASCADE, related_name="lines")
    order_line = models.ForeignKey(PurchaseOrderLine, on_delete=models.PROTECT, related_name="receipt_lines")
    quantity = models.DecimalField(_("quantity (purchase unit)"), max_digits=12, decimal_places=3)
    batch_no = models.CharField(_("batch"), max_length=40)
    expiry_date = models.DateField(_("expiry date"), null=True, blank=True)

    class Meta:
        verbose_name = _("receipt line")
        verbose_name_plural = _("receipt lines")


class SupplierInvoice(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "supplier_invoice"
    STATUS = [
        ("draft", _("Draft")),
        ("posted", _("Posted")),
        ("partially_paid", _("Partially paid")),
        ("paid", _("Paid")),
    ]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    supplier = models.ForeignKey(
        Supplier, verbose_name=_("supplier"), on_delete=models.PROTECT, related_name="invoices"
    )
    receipt = models.ForeignKey(
        GoodsReceipt,
        verbose_name=_("goods receipt"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="supplier_invoices",
    )
    supplier_invoice_no = models.CharField(_("supplier invoice no."), max_length=60)
    invoice_date = models.DateField(_("invoice date"), default=timezone.localdate)
    due_date = models.DateField(_("due date"), null=True, blank=True)
    subtotal = models.DecimalField(_("subtotal"), **MONEY)
    vat_amount = models.DecimalField(_("VAT"), **MONEY)
    total = models.DecimalField(_("total"), **MONEY)
    paid_amount = models.DecimalField(_("paid"), **MONEY)
    status = models.CharField(_("status"), max_length=16, choices=STATUS, default="draft", db_index=True)

    class Meta:
        verbose_name = _("supplier invoice")
        verbose_name_plural = _("supplier invoices")
        ordering = ["-invoice_date"]

    def __str__(self):
        return f"{self.number} · {self.supplier}"

    @property
    def balance(self):
        return self.total - self.paid_amount


class SupplierPayment(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "supplier_payment"
    METHODS = [("cash", _("Cash")), ("transfer", _("Bank transfer")), ("cheque", _("Cheque"))]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    supplier = models.ForeignKey(
        Supplier, verbose_name=_("supplier"), on_delete=models.PROTECT, related_name="payments"
    )
    invoice = models.ForeignKey(
        SupplierInvoice,
        verbose_name=_("invoice"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    amount = models.DecimalField(_("amount"), max_digits=14, decimal_places=2)
    method = models.CharField(_("method"), max_length=10, choices=METHODS, default="transfer")
    payment_date = models.DateField(_("date"), default=timezone.localdate)
    reference = models.CharField(_("reference"), max_length=60, blank=True)

    class Meta:
        verbose_name = _("supplier payment")
        verbose_name_plural = _("supplier payments")
        ordering = ["-payment_date"]

    def __str__(self):
        return self.number


class StockTransfer(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "transfer"
    STATUS = [("draft", _("Draft")), ("posted", _("Posted"))]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    source = models.ForeignKey(Warehouse, verbose_name=_("from"), on_delete=models.PROTECT, related_name="+")
    destination = models.ForeignKey(Warehouse, verbose_name=_("to"), on_delete=models.PROTECT, related_name="+")
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="draft")
    notes = models.CharField(_("notes"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("stock transfer")
        verbose_name_plural = _("stock transfers")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number


class StockTransferLine(models.Model):
    transfer = models.ForeignKey(StockTransfer, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(Item, verbose_name=_("item"), on_delete=models.PROTECT)
    quantity = models.DecimalField(_("quantity"), max_digits=12, decimal_places=3)

    class Meta:
        verbose_name = _("transfer line")
        verbose_name_plural = _("transfer lines")


class StockCount(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "stock_count"
    STATUS = [("draft", _("Draft")), ("posted", _("Posted"))]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    warehouse = models.ForeignKey(Warehouse, verbose_name=_("warehouse"), on_delete=models.PROTECT)
    count_date = models.DateField(_("count date"), default=timezone.localdate)
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="draft")
    notes = models.CharField(_("notes"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("stock count")
        verbose_name_plural = _("stock counts")
        ordering = ["-count_date"]

    def __str__(self):
        return self.number


class StockCountLine(models.Model):
    count = models.ForeignKey(StockCount, on_delete=models.CASCADE, related_name="lines")
    batch = models.ForeignKey(StockBatch, verbose_name=_("batch"), on_delete=models.PROTECT)
    system_quantity = models.DecimalField(_("system quantity"), **QTY)
    counted_quantity = models.DecimalField(
        _("counted quantity"), max_digits=14, decimal_places=3, null=True, blank=True
    )

    class Meta:
        verbose_name = _("count line")
        verbose_name_plural = _("count lines")

    @property
    def difference(self):
        return None if self.counted_quantity is None else self.counted_quantity - self.system_quantity
