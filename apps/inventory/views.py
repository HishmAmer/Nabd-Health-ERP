from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.branching import default_branch
from apps.core.crud import Action, Column, Crud, Inline, badge
from apps.core.exports import pdf_response, xlsx_response

from . import selectors, services
from .forms import (
    InvoiceFromReceiptForm,
    ItemForm,
    OrderFromRequestForm,
    PayForm,
    POLineFormSet,
    PRLineFormSet,
    PurchaseOrderForm,
    PurchaseRequestForm,
    StartCountForm,
    SupplierForm,
    SupplierInvoiceForm,
    SupplierPaymentForm,
    TransferForm,
    TransferLineFormSet,
    WarehouseForm,
)
from .models import (
    GoodsReceipt,
    Item,
    ItemCategory,
    PurchaseOrder,
    PurchaseRequest,
    StockBatch,
    StockCount,
    StockMove,
    StockTransfer,
    Supplier,
    SupplierInvoice,
    SupplierPayment,
    UnitOfMeasure,
    Warehouse,
)


def _status_cell(crud, obj, col):
    if col.field == "status":
        return badge(obj.status, obj.get_status_display())
    return Crud.render_cell(crud, obj, col)


class DraftOnlyMixin:
    """Documents can be edited or deleted only while still drafts."""

    def can_edit(self, request, obj):
        return obj.status == "draft" and super().can_edit(request, obj)

    def can_delete(self, request, obj):
        return obj.status == "draft" and super().can_delete(request, obj)

    def render_cell(self, obj, col):
        return _status_cell(self, obj, col)


# --- master data ---------------------------------------------------------------------------------------------


class ItemCrud(Crud):
    model = Item
    namespace = "inventory"
    icon = "package"
    form_class = ItemForm
    columns = [
        Column("sku", ltr=True, link=True),
        Column("name_ar"),
        Column("generic_name"),
        Column("category"),
        Column("unit"),
        Column("sale_price", num=True),
        Column("avg_cost", num=True),
        Column("is_active"),
    ]
    search_fields = ["sku", "barcode", "name_ar", "name_en", "generic_name"]
    filters = ["category", "is_drug", "is_controlled", "otc_allowed", "is_active"]
    select_related = ["category", "unit"]
    ordering = ["name_ar"]
    form_sections = [
        (_l("Item"), ["sku", "barcode", "name_ar", "name_en", "category", "kind", "is_active"]),
        (
            _l("Drug details"),
            ["is_drug", "generic_name", "strength", "dosage_form", "allergy_class", "is_controlled", "otc_allowed"],
        ),
        (
            _l("Units and prices"),
            ["unit", "purchase_unit", "purchase_factor", "reorder_level", "sale_price", "vat_applicable"],
        ),
    ]
    detail_template = "inventory/item_detail.html"

    def extra_detail_context(self, request, obj):
        batches = obj.batches.filter(quantity__gt=0).select_related("warehouse")
        if request.branch is not None:
            batches = batches.filter(warehouse__branch=request.branch)
        return {
            "batches": batches,
            "moves": selectors.item_card(obj)[:50],
            "on_hand": services.on_hand(obj, branch=request.branch),
        }


class CategoryCrud(Crud):
    model = ItemCategory
    namespace = "inventory"
    slug = "category"
    fields = ["name_ar", "name_en"]
    columns = [Column("name_ar", link=True), Column("name_en")]
    search_fields = ["name_ar", "name_en"]


class UnitCrud(Crud):
    model = UnitOfMeasure
    namespace = "inventory"
    slug = "unit"
    fields = ["code", "name_ar", "name_en"]
    columns = [Column("code", ltr=True, link=True), Column("name_ar"), Column("name_en")]


class WarehouseCrud(Crud):
    model = Warehouse
    namespace = "inventory"
    slug = "warehouse"
    form_class = WarehouseForm
    columns = [
        Column("code", ltr=True, link=True),
        Column("name_ar"),
        Column("branch"),
        Column("kind"),
        Column("is_active"),
    ]
    filters = ["kind", "is_active"]


class SupplierCrud(Crud):
    model = Supplier
    namespace = "inventory"
    slug = "supplier"
    icon = "truck"
    form_class = SupplierForm
    columns = [
        Column("code", ltr=True, link=True),
        Column("name"),
        Column("contact_person"),
        Column("phone", ltr=True),
        Column("payment_terms_days", num=True),
        Column("is_active"),
    ]
    search_fields = ["code", "name", "vat_number", "phone"]
    filters = ["is_active"]
    detail_actions = [Action(_l("Statement"), "inventory:supplier_statement", icon="file-text")]


class BatchCrud(Crud):
    model = StockBatch
    namespace = "inventory"
    slug = "batch"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("item", link=True),
        Column("warehouse"),
        Column("batch_no", ltr=True),
        Column("expiry_date"),
        Column("quantity", num=True),
        Column("unit_cost", num=True),
    ]
    search_fields = ["item__name_ar", "item__sku", "batch_no"]
    filters = ["warehouse"]
    date_filter = "expiry_date"
    select_related = ["item", "warehouse"]
    ordering = ["expiry_date"]

    def get_queryset(self, request):
        qs = super().get_queryset(request).filter(quantity__gt=0)
        return qs.filter(warehouse__branch=request.branch) if request.branch is not None else qs


class MoveCrud(Crud):
    model = StockMove
    namespace = "inventory"
    slug = "move"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("created_at"),
        Column("kind"),
        Column("item"),
        Column("warehouse"),
        Column("batch", accessor=lambda m: m.batch.batch_no if m.batch else "", sortable=False),
        Column("quantity", num=True),
        Column("unit_cost", num=True),
        Column("reference", ltr=True),
    ]
    search_fields = ["item__name_ar", "item__sku", "reference"]
    filters = ["kind", "warehouse"]
    date_filter = "created_at"
    select_related = ["item", "warehouse", "batch"]
    ordering = ["-created_at"]

    def get_queryset(self, request):
        qs = StockMove.objects.select_related(*self.select_related)
        return qs.filter(branch=request.branch) if request.branch is not None else qs


# --- documents -----------------------------------------------------------------------------------------------


class PurchaseRequestCrud(DraftOnlyMixin, Crud):
    model = PurchaseRequest
    namespace = "inventory"
    icon = "clipboard-list"
    form_class = PurchaseRequestForm
    formsets = [(_l("Items"), PRLineFormSet)]
    detail_template = "inventory/request_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("created_at"),
        Column("warehouse"),
        Column("needed_by"),
        Column("status"),
    ]
    search_fields = ["number", "notes"]
    filters = ["status", "warehouse"]
    select_related = ["warehouse"]
    ordering = ["-created_at"]
    inlines = [Inline(_l("Items"), "lines", ["item", Column("quantity", num=True), "notes"])]

    def extra_detail_context(self, request, obj):
        return {"order_form": OrderFromRequestForm(request=request)}


class PurchaseOrderCrud(DraftOnlyMixin, Crud):
    model = PurchaseOrder
    namespace = "inventory"
    icon = "shopping-cart"
    form_class = PurchaseOrderForm
    formsets = [(_l("Lines"), POLineFormSet)]
    detail_template = "inventory/order_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("order_date"),
        Column("supplier"),
        Column("warehouse"),
        Column("total", num=True),
        Column("status"),
    ]
    search_fields = ["number", "supplier__name"]
    filters = ["status", "supplier", "warehouse"]
    date_filter = "order_date"
    select_related = ["supplier", "warehouse"]
    ordering = ["-order_date", "-pk"]

    def on_saved(self, request, obj, created):
        services.recalc_order(obj)

    def extra_detail_context(self, request, obj):
        return {
            "lines": obj.lines.select_related("item"),
            "receipts": obj.receipts.all(),
            "can_receive": obj.status in ("approved", "partially_received")
            and request.user.has_perm("inventory.add_goodsreceipt"),
        }


class GoodsReceiptCrud(Crud):
    model = GoodsReceipt
    namespace = "inventory"
    slug = "receipt"
    allow_create = allow_edit = allow_delete = False
    detail_template = "inventory/receipt_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("received_date"),
        Column("order"),
        Column("supplier", accessor=lambda r: r.order.supplier, sortable=False),
        Column("total", num=True),
        Column("status"),
    ]
    search_fields = ["number", "order__number", "supplier_reference"]
    filters = ["status"]
    date_filter = "received_date"
    select_related = ["order__supplier"]

    def render_cell(self, obj, col):
        return _status_cell(self, obj, col)

    def extra_detail_context(self, request, obj):
        return {
            "lines": obj.lines.select_related("order_line__item"),
            "invoice_form": InvoiceFromReceiptForm(request=request),
        }


class SupplierInvoiceCrud(DraftOnlyMixin, Crud):
    model = SupplierInvoice
    namespace = "inventory"
    slug = "supplierinvoice"
    icon = "file-text"
    form_class = SupplierInvoiceForm
    detail_template = "inventory/invoice_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("invoice_date"),
        Column("supplier"),
        Column("supplier_invoice_no", ltr=True),
        Column("total", num=True),
        Column("paid_amount", num=True),
        Column("due_date"),
        Column("status"),
    ]
    search_fields = ["number", "supplier_invoice_no", "supplier__name"]
    filters = ["status", "supplier"]
    date_filter = "invoice_date"
    select_related = ["supplier"]
    ordering = ["-invoice_date", "-pk"]

    def extra_detail_context(self, request, obj):
        return {"payments": obj.payments.all(), "pay_form": PayForm(initial={"amount": obj.balance}, request=request)}


class SupplierPaymentCrud(Crud):
    model = SupplierPayment
    namespace = "inventory"
    slug = "supplierpayment"
    form_class = SupplierPaymentForm
    allow_edit = allow_delete = False
    columns = [
        Column("number", ltr=True, link=True),
        Column("payment_date"),
        Column("supplier"),
        Column("invoice"),
        Column("method"),
        Column("amount", num=True),
        Column("reference", ltr=True),
    ]
    search_fields = ["number", "reference", "supplier__name"]
    filters = ["method", "supplier"]
    date_filter = "payment_date"
    select_related = ["supplier", "invoice"]

    def form_view(self, request, pk=None):
        # Payments go through the service so invoice balances stay in step.
        if pk is not None or not request.user.has_perm("inventory.add_supplierpayment"):
            raise PermissionDenied
        form = SupplierPaymentForm(request.POST or None, request=request)
        if request.method == "POST" and form.is_valid():
            d = form.cleaned_data
            try:
                payment = services.pay_supplier(
                    supplier=d["supplier"],
                    amount=d["amount"],
                    user=request.user,
                    invoice=d["invoice"],
                    method=d["method"],
                    reference=d["reference"],
                    branch=default_branch(request),
                    payment_date=d["payment_date"],
                )
            except ValidationError as exc:
                form.add_error(None, exc.messages[0])
            else:
                messages.success(request, _("Payment recorded."))
                return redirect("inventory:supplierpayment_detail", payment.pk)
        return render(request, self.form_template, {"crud": self, "form": form, "object": None})


class TransferCrud(DraftOnlyMixin, Crud):
    model = StockTransfer
    namespace = "inventory"
    slug = "transfer"
    icon = "arrow-left-right"
    form_class = TransferForm
    formsets = [(_l("Items"), TransferLineFormSet)]
    columns = [
        Column("number", ltr=True, link=True),
        Column("created_at"),
        Column("source"),
        Column("destination"),
        Column("status"),
    ]
    search_fields = ["number", "notes"]
    filters = ["status"]
    select_related = ["source", "destination"]
    inlines = [Inline(_l("Items"), "lines", ["item", Column("quantity", num=True)])]
    detail_actions = [
        Action(
            _l("Post transfer"),
            "inventory:transfer_post",
            icon="check",
            post=True,
            perm="inventory.approve_stocktransfer",
            confirm=_l("Move the stock now?"),
            condition=lambda o: o.status == "draft",
        )
    ]


class CountCrud(Crud):
    model = StockCount
    namespace = "inventory"
    slug = "count"
    icon = "list-checks"
    allow_edit = False
    detail_template = "inventory/count_detail.html"
    columns = [Column("number", ltr=True, link=True), Column("count_date"), Column("warehouse"), Column("status")]
    filters = ["status", "warehouse"]
    select_related = ["warehouse"]

    def can_delete(self, request, obj):
        return obj.status == "draft" and super().can_delete(request, obj)

    def render_cell(self, obj, col):
        return _status_cell(self, obj, col)

    def form_view(self, request, pk=None):
        if pk is not None or not request.user.has_perm("inventory.add_stockcount"):
            raise PermissionDenied
        form = StartCountForm(request.POST or None, request=request)
        if request.method == "POST" and form.is_valid():
            count = services.start_count(form.cleaned_data["warehouse"], request.user, form.cleaned_data["notes"])
            return redirect("inventory:count_detail", count.pk)
        return render(request, self.form_template, {"crud": self, "form": form, "object": None})

    def extra_detail_context(self, request, obj):
        return {"lines": obj.lines.select_related("batch__item").order_by("batch__item__name_ar")}


# --- function views ------------------------------------------------------------------------------------------


def _scoped(model, request):
    return model.objects.for_branch(request.branch)


@login_required
@permission_required("inventory.view_item", raise_exception=True)
def home(request):
    branch = request.branch
    ctx = {
        "stock_value": selectors.stock_value(branch),
        "low": selectors.low_stock(branch)[:8],
        "low_count": selectors.low_stock(branch).count(),
        "expiring": selectors.near_expiry(branch, 90)[:8],
        "expiring_count": selectors.near_expiry(branch, 90).count(),
        "pending_requests": _scoped(PurchaseRequest, request).filter(status="submitted").count(),
        "open_orders": _scoped(PurchaseOrder, request).filter(status__in=["approved", "partially_received"]).count(),
        "unpaid": _scoped(SupplierInvoice, request).filter(status__in=["posted", "partially_paid"]).count(),
    }
    return render(request, "inventory/home.html", ctx)


@login_required
@permission_required("inventory.view_item", raise_exception=True)
def stock(request):
    warehouse = None
    wid = request.GET.get("warehouse")
    if wid and wid.isdigit():
        warehouse = _scoped(Warehouse, request).filter(pk=wid).first()
    qs = selectors.stock_levels(request.branch, warehouse)
    if request.GET.get("low"):
        qs = qs.filter(reorder_level__gt=0, on_hand__lte=F("reorder_level"))
    elif not request.GET.get("all"):
        qs = qs.filter(on_hand__gt=0)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(name_ar__icontains=q) | Q(name_en__icontains=q) | Q(sku__iexact=q) | Q(generic_name__icontains=q)
        )
    qs = qs.order_by("name_ar")
    if request.GET.get("export") == "xlsx":
        if not request.user.has_perm("inventory.print_item"):
            raise PermissionDenied
        rows = [[i.sku, i.name_ar, str(i.unit), i.on_hand, i.reorder_level, i.avg_cost, i.stock_value] for i in qs]
        return xlsx_response(
            "stock",
            [_("Code"), _("Item"), _("Unit"), _("On hand"), _("Reorder level"), _("Average cost"), _("Value")],
            rows,
            title=_("Stock"),
        )
    return render(
        request,
        "inventory/stock.html",
        {
            "items": qs[:500],
            "warehouses": _scoped(Warehouse, request).filter(is_active=True),
            "warehouse": warehouse,
            "q": q,
        },
    )


@login_required
@permission_required("inventory.view_stockbatch", raise_exception=True)
def expiry(request):
    days = int(request.GET.get("days", 90)) if request.GET.get("days", "90").isdigit() else 90
    return render(
        request, "inventory/expiry.html", {"batches": selectors.near_expiry(request.branch, days), "days": days}
    )


@login_required
@permission_required("inventory.view_supplier", raise_exception=True)
def supplier_statement(request, pk):
    supplier = get_object_or_404(Supplier, pk=pk)
    date_from = parse_date(request.GET.get("date_from", "") or "")
    date_to = parse_date(request.GET.get("date_to", "") or "")
    st = selectors.supplier_statement(supplier, date_from, date_to)
    ctx = {"supplier": supplier, "st": st, "date_from": date_from, "date_to": date_to}
    if request.GET.get("export") == "pdf":
        return pdf_response(f"statement-{supplier.code}", "inventory/pdf/statement.html", ctx, request)
    return render(request, "inventory/statement.html", ctx)


def _run(request, fn, ok, *args, **kwargs):
    try:
        fn(*args, **kwargs)
        messages.success(request, ok)
        return True
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return False


@login_required
@require_POST
def request_action(request, pk, name):
    pr = get_object_or_404(_scoped(PurchaseRequest, request), pk=pk)
    if name == "submit" and request.user.has_perm("inventory.change_purchaserequest"):
        _run(request, services.submit_request, _("Sent for approval."), pr, request.user)
    elif name in ("approve", "reject"):
        _run(request, services.decide_request, _("Decision saved."), pr, request.user, approve=name == "approve")
    elif name == "order" and request.user.has_perm("inventory.add_purchaseorder"):
        form = OrderFromRequestForm(request.POST, request=request)
        if form.is_valid():
            try:
                po = services.order_from_request(pr, request.user, form.cleaned_data["supplier"])
            except ValidationError as exc:
                messages.error(request, exc.messages[0])
            else:
                messages.success(request, _("Purchase order created. Check prices before approving."))
                return redirect("inventory:purchaseorder_update", po.pk)
    else:
        raise PermissionDenied
    return redirect("inventory:purchaserequest_detail", pr.pk)


@login_required
@require_POST
def order_action(request, pk, name):
    po = get_object_or_404(_scoped(PurchaseOrder, request), pk=pk)
    if name == "approve":
        _run(request, services.approve_order, _("Order approved."), po, request.user)
    elif name == "cancel" and request.user.has_perm("inventory.change_purchaseorder"):
        _run(request, services.cancel_order, _("Order cancelled."), po, request.user)
    else:
        raise PermissionDenied
    return redirect("inventory:purchaseorder_detail", po.pk)


@login_required
@permission_required("inventory.print_purchaseorder", raise_exception=True)
def order_pdf(request, pk):
    po = get_object_or_404(_scoped(PurchaseOrder, request).select_related("supplier", "warehouse"), pk=pk)
    return pdf_response(
        po.number, "inventory/pdf/order.html", {"po": po, "lines": po.lines.select_related("item")}, request
    )


@login_required
@permission_required("inventory.add_goodsreceipt", raise_exception=True)
def receive(request, pk):
    po = get_object_or_404(_scoped(PurchaseOrder, request).select_related("supplier", "warehouse"), pk=pk)
    lines = [ln for ln in po.lines.select_related("item") if ln.remaining > 0]
    errors = []
    if request.method == "POST":
        data = []
        for ln in lines:
            raw = request.POST.get(f"qty_{ln.pk}", "").strip()
            if not raw:
                continue
            try:
                qty = Decimal(raw)
            except InvalidOperation:
                errors.append(_("%(item)s: enter a number.") % {"item": ln.item})
                continue
            data.append(
                {
                    "order_line": ln,
                    "quantity": qty,
                    "batch_no": request.POST.get(f"batch_{ln.pk}", "").strip(),
                    "expiry_date": parse_date(request.POST.get(f"expiry_{ln.pk}", "") or ""),
                }
            )
        if not errors:
            try:
                with transaction.atomic():
                    grn = services.create_receipt(po, request.user, data, request.POST.get("supplier_reference", ""))
                    services.post_receipt(grn, request.user)
            except ValidationError as exc:
                errors.extend(exc.messages)
            else:
                messages.success(request, _("Goods received into %(wh)s.") % {"wh": po.warehouse})
                return redirect("inventory:receipt_detail", grn.pk)
    return render(request, "inventory/receive.html", {"po": po, "lines": lines, "errors": errors, "post": request.POST})


@login_required
@permission_required("inventory.add_supplierinvoice", raise_exception=True)
@require_POST
def invoice_receipt(request, pk):
    grn = get_object_or_404(_scoped(GoodsReceipt, request), pk=pk)
    form = InvoiceFromReceiptForm(request.POST, request=request)
    if form.is_valid():
        try:
            inv = services.invoice_from_receipt(
                grn, form.cleaned_data["supplier_invoice_no"], form.cleaned_data["invoice_date"]
            )
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            return redirect("inventory:supplierinvoice_detail", inv.pk)
    else:
        messages.error(request, _("Enter the supplier's invoice number."))
    return redirect("inventory:receipt_detail", grn.pk)


@login_required
@require_POST
def invoice_action(request, pk, name):
    inv = get_object_or_404(_scoped(SupplierInvoice, request), pk=pk)
    if name == "post" and request.user.has_perm("inventory.approve_supplierinvoice"):
        _run(request, services.post_invoice, _("Invoice posted."), inv, request.user)
    elif name == "pay" and request.user.has_perm("inventory.add_supplierpayment"):
        form = PayForm(request.POST, request=request)
        if form.is_valid():
            d = form.cleaned_data
            _run(
                request,
                services.pay_supplier,
                _("Payment recorded."),
                supplier=inv.supplier,
                amount=d["amount"],
                user=request.user,
                invoice=inv,
                method=d["method"],
                reference=d["reference"],
                branch=inv.branch,
            )
        else:
            messages.error(request, _("Check the amount."))
    else:
        raise PermissionDenied
    return redirect("inventory:supplierinvoice_detail", inv.pk)


@login_required
@permission_required("inventory.approve_stocktransfer", raise_exception=True)
@require_POST
def transfer_post(request, pk):
    tr = get_object_or_404(_scoped(StockTransfer, request), pk=pk)
    _run(request, services.post_transfer, _("Transfer posted."), tr, request.user)
    return redirect("inventory:transfer_detail", tr.pk)


@login_required
@require_POST
def count_save(request, pk):
    count = get_object_or_404(_scoped(StockCount, request), pk=pk)
    if not request.user.has_perm("inventory.change_stockcount") or count.status != "draft":
        raise PermissionDenied
    for line in count.lines.all():
        raw = request.POST.get(f"c_{line.pk}", "").strip()
        try:
            value = Decimal(raw) if raw else None
        except InvalidOperation:
            continue
        if value is not None and value < 0:
            continue
        if value != line.counted_quantity:
            line.counted_quantity = value
            line.save(update_fields=["counted_quantity"])
    if request.POST.get("post"):
        try:
            n = services.post_count(count, request.user)
            messages.success(request, _("Count posted with %(n)s adjustments.") % {"n": n})
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, getattr(exc, "messages", [_("You cannot post counts.")])[0])
    else:
        messages.success(request, _("Saved."))
    return redirect(reverse("inventory:count_detail", args=[count.pk]))
