from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.inventory import services
from apps.inventory.models import GoodsReceipt, PurchaseOrder, PurchaseRequest, StockBatch, StockCount, SupplierInvoice
from tests.factories import BranchFactory, DrugFactory, ItemFactory, SupplierFactory, WarehouseFactory

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def wh(branch):
    return WarehouseFactory(branch=branch, kind="main")


def _formset(prefix, rows, extra_fields=()):
    data = {
        f"{prefix}-TOTAL_FORMS": str(len(rows)),
        f"{prefix}-INITIAL_FORMS": "0",
        f"{prefix}-MIN_NUM_FORMS": "0",
        f"{prefix}-MAX_NUM_FORMS": "1000",
    }
    for i, row in enumerate(rows):
        for k, v in row.items():
            data[f"{prefix}-{i}-{k}"] = v
    return data


def test_request_created_with_lines_then_ordered_and_received(client_for, wh, branch):
    store = client_for("storekeeper")
    item = DrugFactory(purchase_factor=D("1"))
    data = {"warehouse": wh.pk, "notes": ""} | _formset(
        "fs0", [{"item": item.pk, "quantity": "20"}, {"item": "", "quantity": ""}]
    )
    resp = store.post(reverse("inventory:purchaserequest_create"), data)
    assert resp.status_code in (200, 302), resp.content[:500]
    pr = PurchaseRequest.objects.get()
    assert pr.lines.count() == 1

    assert store.post(reverse("inventory:request_action", args=[pr.pk, "submit"])).status_code == 302
    pr.refresh_from_db()
    assert pr.status == "submitted"
    # storekeepers cannot approve their own requests
    store.post(reverse("inventory:request_action", args=[pr.pk, "approve"]))
    pr.refresh_from_db()
    assert pr.status == "submitted"

    manager = client_for("complex_manager")
    manager.post(reverse("inventory:request_action", args=[pr.pk, "approve"]))
    pr.refresh_from_db()
    assert pr.status == "approved"
    supplier = SupplierFactory()
    store.post(reverse("inventory:request_action", args=[pr.pk, "order"]), {"supplier": supplier.pk})
    po = PurchaseOrder.objects.get(request=pr)
    store.post(reverse("inventory:order_action", args=[po.pk, "approve"]))
    po.refresh_from_db()
    assert po.status == "draft"  # the person who orders does not approve the order
    manager.post(reverse("inventory:order_action", args=[po.pk, "approve"]))
    po.refresh_from_db()
    assert po.status == "approved"

    line = po.lines.get()
    page = store.get(reverse("inventory:receive", args=[po.pk]))
    assert page.status_code == 200
    expiry = (timezone.localdate() + timedelta(days=200)).isoformat()
    resp = store.post(
        reverse("inventory:receive", args=[po.pk]),
        {f"qty_{line.pk}": "20", f"batch_{line.pk}": "L1", f"expiry_{line.pk}": expiry},
    )
    assert resp.status_code == 302
    grn = GoodsReceipt.objects.get()
    assert grn.status == "posted"
    assert StockBatch.objects.get(item=item).quantity == 20

    assert manager.get(reverse("inventory:receipt_detail", args=[grn.pk])).status_code == 200
    assert manager.get(reverse("inventory:order_pdf", args=[po.pk])).status_code == 200


def test_receive_rejects_drug_without_expiry(client_for, wh, branch):
    item = DrugFactory()
    po = PurchaseOrder.objects.create(branch=branch, supplier=SupplierFactory(), warehouse=wh, status="approved")
    line = po.lines.create(item=item, quantity=5, unit_price=D("2"))
    store = client_for("storekeeper")
    resp = store.post(reverse("inventory:receive", args=[po.pk]), {f"qty_{line.pk}": "5", f"batch_{line.pk}": "X"})
    assert resp.status_code == 200
    assert not GoodsReceipt.objects.exists()


def test_order_form_lines_and_totals(admin_client, wh):
    item = ItemFactory()
    data = {"supplier": SupplierFactory().pk, "warehouse": wh.pk, "order_date": timezone.localdate().isoformat()}
    data |= _formset("fs0", [{"item": item.pk, "quantity": "10", "factor": "1", "unit_price": "3", "vat_rate": "15"}])
    resp = admin_client.post(reverse("inventory:purchaseorder_create"), data)
    assert resp.status_code in (200, 302)
    po = PurchaseOrder.objects.get()
    assert po.total == D("34.50")


def test_invoice_and_payment_views(admin_client, wh, branch):
    item = ItemFactory()
    po = PurchaseOrder.objects.create(branch=branch, supplier=SupplierFactory(), warehouse=wh, status="approved")
    line = po.lines.create(item=item, quantity=4, unit_price=D("10"), vat_rate=D("15"))
    grn = services.create_receipt(po, admin_client.user, [{"order_line": line, "quantity": 4}])
    services.post_receipt(grn, admin_client.user)
    admin_client.post(reverse("inventory:invoice_receipt", args=[grn.pk]), {"supplier_invoice_no": "S-1"})
    inv = SupplierInvoice.objects.get()
    admin_client.post(reverse("inventory:invoice_action", args=[inv.pk, "post"]))
    inv.refresh_from_db()
    assert inv.status == "posted"
    admin_client.post(reverse("inventory:invoice_action", args=[inv.pk, "pay"]), {"amount": "46", "method": "transfer"})
    inv.refresh_from_db()
    assert inv.status == "paid"
    resp = admin_client.get(reverse("inventory:supplier_statement", args=[po.supplier_id]))
    assert resp.status_code == 200


def test_count_save_and_post(admin_client, wh):
    item = ItemFactory()
    services.receive_stock(item=item, warehouse=wh, quantity=10, unit_cost=D("1"), batch_no="C1")
    count = services.start_count(wh, admin_client.user)
    line = count.lines.get()
    admin_client.post(reverse("inventory:count_save", args=[count.pk]), {f"c_{line.pk}": "7", "post": "1"})
    count = StockCount.objects.get(pk=count.pk)
    assert count.status == "posted"
    assert StockBatch.objects.get(item=item).quantity == 7


def test_pages_render_and_branch_isolation(client_for, wh, branch):
    other = WarehouseFactory(branch=BranchFactory(code="B2"))
    item = ItemFactory(reorder_level=5)
    services.receive_stock(item=item, warehouse=other, quantity=50, unit_cost=D("1"), batch_no="O1")
    store = client_for("storekeeper")
    for name in [
        "home",
        "stock",
        "expiry",
        "item_list",
        "purchaserequest_list",
        "purchaseorder_list",
        "receipt_list",
        "transfer_list",
        "count_list",
        "supplier_list",
    ]:
        assert store.get(reverse(f"inventory:{name}")).status_code == 200, name
    assert store.get(reverse("inventory:item_detail", args=[item.pk])).status_code == 200
    # stock held in another branch is invisible here
    page = store.get(reverse("inventory:stock")).content.decode()
    assert "O1" not in page
    assert store.get(reverse("inventory:warehouse_detail", args=[other.pk])).status_code == 404
    xlsx = store.get(reverse("inventory:stock") + "?export=xlsx")
    assert xlsx["Content-Type"].startswith("application/vnd.openxmlformats")


def test_api_stock_is_branch_scoped(client_for, wh, branch):
    item = ItemFactory()
    services.receive_stock(item=item, warehouse=wh, quantity=3, unit_cost=D("1"), batch_no="A")
    services.receive_stock(
        item=item,
        warehouse=WarehouseFactory(branch=BranchFactory(code="B9")),
        quantity=40,
        unit_cost=D("1"),
        batch_no="Z",
    )
    store = client_for("storekeeper")
    rows = store.get("/api/v1/stock/", {"search": item.sku}).json()
    rows = rows.get("results", rows)
    assert D(str(rows[0]["on_hand"])) == 3
