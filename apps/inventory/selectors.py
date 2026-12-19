from datetime import timedelta
from decimal import Decimal

from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import Item, StockBatch, SupplierInvoice, SupplierPayment

ZERO = Decimal("0")


def _branch_q(branch, prefix="batches__"):
    return Q(**{f"{prefix}warehouse__branch": branch}) if branch is not None else Q()


def stock_levels(branch=None, warehouse=None):
    """Items with quantity on hand and stock value at average cost."""
    cond = Q(batches__quantity__gt=0) & _branch_q(branch)
    if warehouse is not None:
        cond &= Q(batches__warehouse=warehouse)
    qty = Coalesce(Sum("batches__quantity", filter=cond), Value(ZERO), output_field=DecimalField())
    return (
        Item.objects.filter(is_active=True)
        .select_related("unit", "category")
        .annotate(on_hand=qty)
        .annotate(stock_value=ExpressionWrapper(F("on_hand") * F("avg_cost"), output_field=DecimalField()))
    )


def low_stock(branch=None):
    return stock_levels(branch).filter(reorder_level__gt=0, on_hand__lte=F("reorder_level")).order_by("on_hand")


def near_expiry(branch=None, days=90):
    today = timezone.localdate()
    qs = StockBatch.objects.filter(
        quantity__gt=0, expiry_date__isnull=False, expiry_date__lte=today + timedelta(days=days)
    )
    if branch is not None:
        qs = qs.filter(warehouse__branch=branch)
    return qs.select_related("item", "warehouse").order_by("expiry_date")


def stock_value(branch=None):
    qs = StockBatch.objects.filter(quantity__gt=0)
    if branch is not None:
        qs = qs.filter(warehouse__branch=branch)
    total = qs.aggregate(v=Sum(F("quantity") * F("item__avg_cost"), output_field=DecimalField()))["v"]
    return (total or ZERO).quantize(Decimal("0.01"))


def supplier_statement(supplier, date_from=None, date_to=None):
    """Invoices (credit) and payments (debit) with a running balance owed to the supplier."""
    invoices = SupplierInvoice.objects.filter(supplier=supplier).exclude(status="draft")
    payments = SupplierPayment.objects.filter(supplier=supplier)
    opening = ZERO
    if date_from:
        opening = (invoices.filter(invoice_date__lt=date_from).aggregate(s=Sum("total"))["s"] or ZERO) - (
            payments.filter(payment_date__lt=date_from).aggregate(s=Sum("amount"))["s"] or ZERO
        )
        invoices = invoices.filter(invoice_date__gte=date_from)
        payments = payments.filter(payment_date__gte=date_from)
    if date_to:
        invoices = invoices.filter(invoice_date__lte=date_to)
        payments = payments.filter(payment_date__lte=date_to)
    rows = [
        {
            "date": i.invoice_date,
            "ref": i.number,
            "doc": i.supplier_invoice_no,
            "credit": i.total,
            "debit": ZERO,
            "kind": "invoice",
            "pk": i.pk,
        }
        for i in invoices
    ]
    rows += [
        {
            "date": p.payment_date,
            "ref": p.number,
            "doc": p.reference,
            "credit": ZERO,
            "debit": p.amount,
            "kind": "payment",
            "pk": p.pk,
        }
        for p in payments
    ]
    rows.sort(key=lambda r: (r["date"], r["ref"]))
    balance = opening
    for r in rows:
        balance += r["credit"] - r["debit"]
        r["balance"] = balance
    return {"opening": opening, "rows": rows, "closing": balance}


def item_card(item, warehouse=None, limit=200):
    qs = item.moves.select_related("warehouse", "batch", "created_by")
    if warehouse is not None:
        qs = qs.filter(warehouse=warehouse)
    return qs.order_by("-created_at")[:limit]
