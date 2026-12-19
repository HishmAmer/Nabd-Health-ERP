"""Stock and purchasing logic. Quantities in stock are always in the item's base unit."""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from . import signals
from .models import (
    GoodsReceipt,
    GoodsReceiptLine,
    Item,
    PurchaseOrder,
    PurchaseOrderLine,
    StockBatch,
    StockCount,
    StockCountLine,
    StockMove,
    StockTransfer,
    SupplierInvoice,
    SupplierPayment,
)

CENT = Decimal("0.01")
ZERO = Decimal("0")


class InsufficientStock(ValidationError):
    def __init__(self, item, needed, available):
        self.item, self.needed, self.available = item, needed, available
        super().__init__(
            _("Not enough stock of %(item)s: needed %(needed)s, available %(available)s.")
            % {"item": item, "needed": f"{needed.normalize():f}", "available": f"{available.normalize():f}"}
        )


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


# --- stock primitives ----------------------------------------------------------------------------------------


def on_hand(item, warehouse=None, branch=None):
    qs = StockBatch.objects.filter(item=item)
    if warehouse is not None:
        qs = qs.filter(warehouse=warehouse)
    if branch is not None:
        qs = qs.filter(warehouse__branch=branch)
    return qs.aggregate(q=Sum("quantity"))["q"] or ZERO


def _update_average_cost(item, qty_in, unit_cost):
    """Weighted average over all stock on hand (every warehouse) before the receipt."""
    item = Item.objects.select_for_update().get(pk=item.pk)
    current = on_hand(item)
    if current <= 0:
        item.avg_cost = unit_cost
    else:
        item.avg_cost = ((current * item.avg_cost) + (qty_in * unit_cost)) / (current + qty_in)
    item.save(update_fields=["avg_cost", "updated_at"])
    return item.avg_cost


@transaction.atomic
def receive_stock(
    *,
    item,
    warehouse,
    quantity,
    unit_cost,
    batch_no,
    expiry_date=None,
    kind="receipt",
    reference="",
    user=None,
    affect_cost=True,
):
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise ValidationError(_("Quantity must be greater than zero."))
    if item.is_drug and not expiry_date and kind == "receipt":
        raise ValidationError(_("%(item)s: expiry date is required for drugs.") % {"item": item})
    if affect_cost:
        _update_average_cost(item, quantity, Decimal(unit_cost))
    batch, created = StockBatch.objects.select_for_update().get_or_create(
        item=item,
        warehouse=warehouse,
        batch_no=batch_no or "-",
        defaults={"expiry_date": expiry_date, "quantity": ZERO, "unit_cost": unit_cost},
    )
    if not created and expiry_date and batch.expiry_date and batch.expiry_date != expiry_date:
        raise ValidationError(_("Batch %(batch)s already exists with another expiry date.") % {"batch": batch_no})
    batch.quantity = F("quantity") + quantity
    if expiry_date and not batch.expiry_date:
        batch.expiry_date = expiry_date
    batch.save(update_fields=["quantity", "expiry_date"])
    batch.refresh_from_db()
    return StockMove.objects.create(
        branch=warehouse.branch,
        item=item,
        warehouse=warehouse,
        batch=batch,
        kind=kind,
        quantity=quantity,
        unit_cost=unit_cost,
        reference=reference,
        created_by=user,
    )


def fefo_batches(item, warehouse, include_expired=False):
    qs = StockBatch.objects.filter(item=item, warehouse=warehouse, quantity__gt=0)
    if not include_expired:
        qs = qs.filter(Q(expiry_date__isnull=True) | Q(expiry_date__gte=timezone.localdate()))
    return qs.order_by(F("expiry_date").asc(nulls_last=True), "received_at", "pk")


@transaction.atomic
def issue_stock(*, item, warehouse, quantity, kind="issue", reference="", user=None, batch=None):
    """First-expiry-first-out issue across batches (or from one batch). Returns the stock moves created."""
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise ValidationError(_("Quantity must be greater than zero."))
    if batch is not None:
        batches = list(StockBatch.objects.select_for_update().filter(pk=batch.pk, warehouse=warehouse))
    else:
        batches = list(fefo_batches(item, warehouse).select_for_update())
    available = sum((b.quantity for b in batches), ZERO)
    if available < quantity:
        raise InsufficientStock(item, quantity, available)
    moves, remaining = [], quantity
    cost = Item.objects.get(pk=item.pk).avg_cost
    for b in batches:
        if remaining <= 0:
            break
        take = min(b.quantity, remaining)
        b.quantity -= take
        b.save(update_fields=["quantity"])
        moves.append(
            StockMove.objects.create(
                branch=warehouse.branch,
                item=item,
                warehouse=warehouse,
                batch=b,
                kind=kind,
                quantity=-take,
                unit_cost=cost,
                reference=reference,
                created_by=user,
            )
        )
        remaining -= take
    return moves


@transaction.atomic
def return_to_batch(*, batch, quantity, reference="", user=None, kind="return"):
    """Puts stock back into the batch it left from; cost stays at the item's average."""
    quantity = Decimal(quantity)
    StockBatch.objects.filter(pk=batch.pk).update(quantity=F("quantity") + quantity)
    return StockMove.objects.create(
        branch=batch.warehouse.branch,
        item=batch.item,
        warehouse=batch.warehouse,
        batch=batch,
        kind=kind,
        quantity=quantity,
        unit_cost=batch.item.avg_cost,
        reference=reference,
        created_by=user,
    )


# --- purchase requests ---------------------------------------------------------------------------------------


def submit_request(pr, user):
    if pr.status != "draft":
        raise ValidationError(_("Only drafts can be submitted."))
    if not pr.lines.exists():
        raise ValidationError(_("Add at least one line."))
    pr.status = "submitted"
    pr.save(update_fields=["status", "updated_at"])
    from apps.notifications.services import notify_users_with_perm

    transaction.on_commit(
        lambda: notify_users_with_perm(
            "inventory.approve_purchaserequest",
            _("Purchase request to approve"),
            pr.number,
            f"/inventory/purchaserequest/{pr.pk}/",
            branch=pr.branch,
        )
    )
    return pr


def decide_request(pr, user, approve=True):
    if not user.has_perm("inventory.approve_purchaserequest"):
        raise PermissionDenied
    if pr.status != "submitted":
        raise ValidationError(_("Only submitted requests can be approved or rejected."))
    pr.status = "approved" if approve else "rejected"
    pr.approved_by, pr.approved_at = user, timezone.now()
    pr.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
    return pr


@transaction.atomic
def order_from_request(pr, user, supplier):
    if pr.status != "approved":
        raise ValidationError(_("Approve the request before ordering."))
    po = PurchaseOrder.objects.create(
        created_by=user, branch=pr.branch, supplier=supplier, warehouse=pr.warehouse, request=pr
    )
    for line in pr.lines.select_related("item"):
        factor = line.item.purchase_factor or Decimal("1")
        PurchaseOrderLine.objects.create(
            order=po,
            item=line.item,
            quantity=(line.quantity / factor).quantize(Decimal("0.001")),
            factor=factor,
            unit_price=money(line.item.avg_cost * factor),
            vat_rate=Decimal("15") if line.item.vat_applicable else ZERO,
        )
    recalc_order(po)
    pr.status = "ordered"
    pr.save(update_fields=["status", "updated_at"])
    return po


# --- purchase orders -----------------------------------------------------------------------------------------


def recalc_order(po):
    subtotal = vat = ZERO
    for line in po.lines.all():
        lt = line.quantity * line.unit_price
        subtotal += lt
        vat += lt * line.vat_rate / 100
    po.subtotal, po.vat_amount = money(subtotal), money(vat)
    po.total = po.subtotal + po.vat_amount
    po.save(update_fields=["subtotal", "vat_amount", "total", "updated_at"])
    return po


def approve_order(po, user):
    if not user.has_perm("inventory.approve_purchaseorder"):
        raise PermissionDenied
    if po.status != "draft":
        raise ValidationError(_("Only draft orders can be approved."))
    if not po.lines.exists():
        raise ValidationError(_("Add at least one line."))
    recalc_order(po)
    po.status, po.approved_by = "approved", user
    po.save(update_fields=["status", "approved_by", "updated_at"])
    return po


def cancel_order(po, user):
    if po.status not in ("draft", "approved") or po.receipts.filter(status="posted").exists():
        raise ValidationError(_("Orders with posted receipts cannot be cancelled."))
    po.status = "cancelled"
    po.save(update_fields=["status", "updated_at"])
    return po


# --- goods receipts ------------------------------------------------------------------------------------------


@transaction.atomic
def create_receipt(po, user, lines, supplier_reference=""):
    """``lines``: dicts with order_line, quantity (purchase units), batch_no, expiry_date."""
    if po.status not in ("approved", "partially_received"):
        raise ValidationError(_("Approve the order before receiving."))
    lines = [ln for ln in lines if Decimal(ln.get("quantity") or 0) > 0]
    if not lines:
        raise ValidationError(_("Enter a received quantity for at least one line."))
    grn = GoodsReceipt.objects.create(
        created_by=user, branch=po.branch, order=po, supplier_reference=supplier_reference
    )
    for ln in lines:
        ol = ln["order_line"]
        if ol.order_id != po.pk:
            raise ValidationError(_("Line does not belong to this order."))
        GoodsReceiptLine.objects.create(
            receipt=grn,
            order_line=ol,
            quantity=Decimal(ln["quantity"]),
            batch_no=ln.get("batch_no") or "-",
            expiry_date=ln.get("expiry_date"),
        )
    return grn


@transaction.atomic
def post_receipt(grn, user):
    if GoodsReceipt.objects.select_for_update().get(pk=grn.pk).status != "draft":
        raise ValidationError(_("This receipt is already posted."))
    po = grn.order
    total = ZERO
    for line in grn.lines.select_related("order_line__item"):
        ol = PurchaseOrderLine.objects.select_for_update().get(pk=line.order_line_id)
        if line.quantity > ol.remaining:
            raise ValidationError(
                _("%(item)s: received more than ordered (%(left)s left).")
                % {"item": ol.item, "left": f"{ol.remaining.normalize():f}"}
            )
        base_qty = line.quantity * ol.factor
        unit_cost = ol.unit_price / ol.factor
        receive_stock(
            item=ol.item,
            warehouse=po.warehouse,
            quantity=base_qty,
            unit_cost=unit_cost,
            batch_no=line.batch_no,
            expiry_date=line.expiry_date,
            reference=grn.number,
            user=user,
        )
        ol.received_quantity += line.quantity
        ol.save(update_fields=["received_quantity"])
        total += line.quantity * ol.unit_price
    grn.total, grn.status = money(total), "posted"
    grn.save(update_fields=["total", "status", "updated_at"])
    lines = list(po.lines.all())
    po.status = "received" if all(ln.remaining <= 0 for ln in lines) else "partially_received"
    po.save(update_fields=["status", "updated_at"])
    transaction.on_commit(lambda: signals.goods_received.send(GoodsReceipt, receipt=grn))
    return grn


# --- supplier invoices and payments --------------------------------------------------------------------------


@transaction.atomic
def invoice_from_receipt(grn, supplier_invoice_no, invoice_date=None):
    if grn.status != "posted":
        raise ValidationError(_("Post the receipt first."))
    if grn.supplier_invoices.exists():
        raise ValidationError(_("This receipt is already invoiced."))
    subtotal = vat = ZERO
    for line in grn.lines.select_related("order_line"):
        lt = line.quantity * line.order_line.unit_price
        subtotal += lt
        vat += lt * line.order_line.vat_rate / 100
    supplier = grn.order.supplier
    invoice_date = invoice_date or timezone.localdate()
    inv = SupplierInvoice.objects.create(
        branch=grn.branch,
        supplier=supplier,
        receipt=grn,
        supplier_invoice_no=supplier_invoice_no,
        invoice_date=invoice_date,
        due_date=invoice_date + timezone.timedelta(days=supplier.payment_terms_days),
        subtotal=money(subtotal),
        vat_amount=money(vat),
        total=money(subtotal) + money(vat),
    )
    return inv


def post_invoice(inv, user):
    if inv.status != "draft":
        raise ValidationError(_("This invoice is already posted."))
    if inv.total <= 0:
        raise ValidationError(_("Invoice total must be greater than zero."))
    inv.status = "posted"
    inv.save(update_fields=["status", "updated_at"])
    transaction.on_commit(lambda: signals.supplier_invoice_posted.send(SupplierInvoice, invoice=inv))
    return inv


@transaction.atomic
def pay_supplier(
    *, supplier, amount, user, invoice=None, method="transfer", reference="", branch=None, payment_date=None
):
    amount = money(amount)
    if amount <= 0:
        raise ValidationError(_("Amount must be greater than zero."))
    if invoice is not None:
        invoice = SupplierInvoice.objects.select_for_update().get(pk=invoice.pk)
        if invoice.status == "draft":
            raise ValidationError(_("Post the invoice before paying it."))
        if amount > invoice.balance:
            raise ValidationError(_("Amount is more than the invoice balance (%(b)s).") % {"b": invoice.balance})
    payment = SupplierPayment.objects.create(
        created_by=user,
        branch=branch or (invoice.branch if invoice else user.branch),
        supplier=supplier,
        invoice=invoice,
        amount=amount,
        method=method,
        reference=reference,
        payment_date=payment_date or timezone.localdate(),
    )
    if invoice is not None:
        invoice.paid_amount += amount
        invoice.status = "paid" if invoice.balance <= 0 else "partially_paid"
        invoice.save(update_fields=["paid_amount", "status", "updated_at"])
    transaction.on_commit(lambda: signals.supplier_paid.send(SupplierPayment, payment=payment))
    return payment


# --- transfers and counts ------------------------------------------------------------------------------------


@transaction.atomic
def post_transfer(transfer, user):
    if StockTransfer.objects.select_for_update().get(pk=transfer.pk).status != "draft":
        raise ValidationError(_("This transfer is already posted."))
    if transfer.source_id == transfer.destination_id:
        raise ValidationError(_("Source and destination must differ."))
    lines = list(transfer.lines.select_related("item"))
    if not lines:
        raise ValidationError(_("Add at least one line."))
    for line in lines:
        for move in issue_stock(
            item=line.item,
            warehouse=transfer.source,
            quantity=line.quantity,
            kind="transfer_out",
            reference=transfer.number,
            user=user,
        ):
            src = move.batch
            receive_stock(
                item=line.item,
                warehouse=transfer.destination,
                quantity=-move.quantity,
                unit_cost=move.unit_cost,
                batch_no=src.batch_no,
                expiry_date=src.expiry_date,
                kind="transfer_in",
                reference=transfer.number,
                user=user,
                affect_cost=False,
            )
    transfer.status = "posted"
    transfer.save(update_fields=["status", "updated_at"])
    return transfer


@transaction.atomic
def start_count(warehouse, user, notes=""):
    count = StockCount.objects.create(created_by=user, branch=warehouse.branch, warehouse=warehouse, notes=notes)
    StockCountLine.objects.bulk_create(
        [
            StockCountLine(count=count, batch=b, system_quantity=b.quantity)
            for b in StockBatch.objects.filter(warehouse=warehouse, quantity__gt=0).select_related("item")
        ]
    )
    return count


@transaction.atomic
def post_count(count, user):
    if StockCount.objects.select_for_update().get(pk=count.pk).status != "draft":
        raise ValidationError(_("This count is already posted."))
    if not user.has_perm("inventory.approve_stockcount"):
        raise PermissionDenied
    adjustments = 0
    for line in count.lines.select_related("batch__item", "batch__warehouse"):
        if line.counted_quantity is None:
            continue
        batch = StockBatch.objects.select_for_update().get(pk=line.batch_id)
        diff = line.counted_quantity - batch.quantity
        if diff == 0:
            continue
        batch.quantity = line.counted_quantity
        batch.save(update_fields=["quantity"])
        StockMove.objects.create(
            branch=count.branch,
            item=batch.item,
            warehouse=batch.warehouse,
            batch=batch,
            kind="adjustment",
            quantity=diff,
            unit_cost=batch.item.avg_cost,
            reference=count.number,
            created_by=user,
        )
        adjustments += 1
    count.status = "posted"
    count.save(update_fields=["status", "updated_at"])
    transaction.on_commit(lambda: signals.stock_adjusted.send(StockCount, count=count))
    return adjustments
