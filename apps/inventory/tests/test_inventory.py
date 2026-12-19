from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from apps.inventory import selectors, services
from apps.inventory.models import PurchaseOrderLine, PurchaseRequest, PurchaseRequestLine, StockBatch, StockTransfer
from tests.factories import DrugFactory, ItemFactory, SupplierFactory, WarehouseFactory

pytestmark = pytest.mark.django_db
D = Decimal
TODAY = timezone.localdate()


@pytest.fixture
def wh(branch):
    return WarehouseFactory(branch=branch, kind="pharmacy")


def _receive(item, wh, qty, cost, batch, days):
    return services.receive_stock(
        item=item, warehouse=wh, quantity=qty, unit_cost=cost, batch_no=batch, expiry_date=TODAY + timedelta(days=days)
    )


def test_weighted_average_cost(wh):
    item = DrugFactory()
    _receive(item, wh, 10, D("2"), "A", 100)
    _receive(item, wh, 30, D("4"), "B", 200)
    item.refresh_from_db()
    assert item.avg_cost == D("3.5")


def test_drug_requires_expiry(wh):
    with pytest.raises(ValidationError):
        services.receive_stock(item=DrugFactory(), warehouse=wh, quantity=5, unit_cost=1, batch_no="X")


def test_fefo_takes_earliest_expiry_and_skips_expired(wh):
    item = DrugFactory()
    late = _receive(item, wh, 10, D("1"), "LATE", 300).batch
    early = _receive(item, wh, 5, D("1"), "EARLY", 30).batch
    expired = StockBatch.objects.create(
        item=item, warehouse=wh, batch_no="OLD", quantity=50, expiry_date=TODAY - timedelta(days=1)
    )
    moves = services.issue_stock(item=item, warehouse=wh, quantity=8)
    assert [(m.batch_id, m.quantity) for m in moves] == [(early.pk, D("-5")), (late.pk, D("-3"))]
    expired.refresh_from_db()
    assert expired.quantity == 50
    with pytest.raises(services.InsufficientStock):
        services.issue_stock(item=item, warehouse=wh, quantity=8)


def test_purchase_cycle(make_user, wh, branch):
    storekeeper = make_user("storekeeper")
    manager = make_user("complex_manager")
    item = DrugFactory(purchase_factor=D("10"), avg_cost=D("1.5"))
    pr = PurchaseRequest.objects.create(branch=branch, warehouse=wh)
    PurchaseRequestLine.objects.create(request=pr, item=item, quantity=100)
    services.submit_request(pr, storekeeper)
    with pytest.raises(PermissionDenied):
        services.decide_request(pr, storekeeper)
    services.decide_request(pr, manager)
    po = services.order_from_request(pr, storekeeper, SupplierFactory())
    line = po.lines.get()
    assert line.quantity == 10 and line.unit_price == D("15.00")
    services.approve_order(po, manager)
    grn = services.create_receipt(
        po,
        storekeeper,
        [{"order_line": line, "quantity": 4, "batch_no": "B1", "expiry_date": TODAY + timedelta(days=365)}],
    )
    services.post_receipt(grn, storekeeper)
    po.refresh_from_db()
    assert po.status == "partially_received"
    assert services.on_hand(item, wh) == 40
    grn2 = services.create_receipt(
        po,
        storekeeper,
        [{"order_line": line, "quantity": 7, "batch_no": "B2", "expiry_date": TODAY + timedelta(days=365)}],
    )
    with pytest.raises(ValidationError):
        services.post_receipt(grn2, storekeeper)
    inv = services.invoice_from_receipt(grn, "S-991")
    assert inv.total == D("60.00")
    services.post_invoice(inv, storekeeper)
    services.pay_supplier(supplier=inv.supplier, amount=D("25"), user=storekeeper, invoice=inv)
    inv.refresh_from_db()
    assert inv.status == "partially_paid" and inv.balance == D("35.00")
    with pytest.raises(ValidationError):
        services.pay_supplier(supplier=inv.supplier, amount=D("40"), user=storekeeper, invoice=inv)
    st = selectors.supplier_statement(inv.supplier)
    assert st["closing"] == D("35.00")


def test_vat_on_order(make_user, wh, branch):
    from apps.inventory.models import PurchaseOrder

    po = PurchaseOrder.objects.create(branch=branch, supplier=SupplierFactory(), warehouse=wh)
    PurchaseOrderLine.objects.create(order=po, item=ItemFactory(), quantity=2, unit_price=D("50"), vat_rate=15)
    services.recalc_order(po)
    assert (po.subtotal, po.vat_amount, po.total) == (D("100.00"), D("15.00"), D("115.00"))


def test_transfer_keeps_batch_and_expiry(wh, branch, make_user):
    user = make_user("storekeeper")
    main = WarehouseFactory(branch=branch, kind="main")
    item = DrugFactory()
    _receive(item, main, 20, D("3"), "T1", 90)
    tr = StockTransfer.objects.create(branch=branch, source=main, destination=wh)
    tr.lines.create(item=item, quantity=12)
    services.post_transfer(tr, user)
    moved = StockBatch.objects.get(warehouse=wh, item=item)
    assert moved.batch_no == "T1" and moved.quantity == 12 and moved.expiry_date == TODAY + timedelta(days=90)
    item.refresh_from_db()
    assert item.avg_cost == D("3")


def test_stock_count_adjusts(wh, make_user):
    item = DrugFactory()
    _receive(item, wh, 10, D("1"), "C1", 90)
    count = services.start_count(wh, make_user("storekeeper"))
    count.lines.update(counted_quantity=8)
    with pytest.raises(PermissionDenied):
        services.post_count(count, make_user("reception"))
    assert services.post_count(count, make_user("complex_manager")) == 1
    assert services.on_hand(item, wh) == 8


def test_low_stock_and_near_expiry(wh, branch):
    item = DrugFactory(reorder_level=50)
    _receive(item, wh, 10, D("1"), "N1", 20)
    assert item in selectors.low_stock(branch)
    assert selectors.near_expiry(branch, days=30).count() == 1
    assert selectors.stock_value(branch) == D("10.00")
