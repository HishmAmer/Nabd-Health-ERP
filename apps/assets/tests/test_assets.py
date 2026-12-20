import datetime as dt
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.assets import services, tasks
from apps.assets.models import Asset, AssetCategory, DepreciationEntry, MaintenanceTicket
from apps.finance.selectors import balance_of
from apps.notifications.models import InAppNotification

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def asset(branch):
    a = Asset(
        branch=branch,
        name_ar="جهاز سونار",
        category=AssetCategory.objects.get(code="imaging"),
        purchase_date=dt.date(2026, 10, 10),
        in_service_date=dt.date(2026, 10, 15),
        cost=D("12000"),
        useful_life_months=12,
    )
    services.prepare_new_asset(a)
    a.save()
    return a


def test_category_defaults_and_maintenance_date(branch):
    a = Asset(
        branch=branch,
        name_ar="محلل",
        category=AssetCategory.objects.get(code="lab"),
        in_service_date=dt.date(2026, 1, 1),
        cost=D("5000"),
        useful_life_months=0,
    )
    services.prepare_new_asset(a)
    assert a.useful_life_months == 60 and a.maintenance_interval_days == 90
    assert a.next_maintenance == dt.date(2026, 4, 1)
    a.salvage_value = D("6000")
    with pytest.raises(ValidationError):
        services.prepare_new_asset(a)


def test_straight_line_depreciation(branch, asset, admin_user):
    assert services.run_depreciation(branch, 2026, 10, admin_user) == (None, [])  # in-service month is free
    entry, rows = services.run_depreciation(branch, 2026, 11, admin_user)
    assert len(rows) == 1 and rows[0].amount == D("1000") and entry.status == "posted"
    assert services.run_depreciation(branch, 2026, 11, admin_user) == (None, [])  # idempotent
    services.run_depreciation(branch, 2026, 12, admin_user)
    asset.refresh_from_db()
    assert asset.accumulated_depreciation == D("2000") and asset.book_value == D("10000")
    assert balance_of("DEPRECIATION", branch) == D("2000") and balance_of("ACC_DEPRECIATION", branch) == D("-2000")
    upcoming = services.projection(asset)
    assert upcoming[0]["period"] == "2027-01" and len(upcoming) == 10 and upcoming[-1]["book_value"] == 0
    with pytest.raises(ValidationError):
        services.run_depreciation(branch, 2027, 3, admin_user)


def test_last_month_takes_the_rounding(branch):
    a = Asset.objects.create(
        branch=branch,
        name_ar="كرسي",
        category=AssetCategory.objects.get(code="furniture"),
        in_service_date=dt.date(2026, 8, 31),
        purchase_date=dt.date(2026, 8, 1),
        cost=D("1000"),
        useful_life_months=3,
    )
    for month in (9, 10, 11, 12):
        services.run_depreciation(branch, 2026, month)
    amounts = list(DepreciationEntry.objects.filter(asset=a).order_by("month").values_list("amount", flat=True))
    assert amounts == [D("333.33"), D("333.33"), D("333.34")]


def test_capitalize_and_dispose(branch, asset, make_user):
    storekeeper, accountant, manager = make_user("storekeeper"), make_user("accountant"), make_user("complex_manager")
    with pytest.raises(PermissionDenied):
        services.capitalize(asset, storekeeper)
    services.capitalize(asset, accountant, "BANK")
    assert balance_of("FIXED_ASSETS", branch) == D("12000") and balance_of("BANK", branch) == D("-12000")
    with pytest.raises(ValidationError):
        services.capitalize(asset, accountant)
    services.run_depreciation(branch, 2026, 11)
    services.run_depreciation(branch, 2026, 12)
    with pytest.raises(ValidationError):
        services.dispose(asset, manager, proceeds=D("9000"))  # reason required
    services.dispose(asset, manager, timezone.localdate(), D("9000"), "Replaced", "CASH")
    asset.refresh_from_db()
    assert asset.status == "disposed" and asset.next_maintenance is None
    assert balance_of("FIXED_ASSETS", branch) == 0 and balance_of("ACC_DEPRECIATION", branch) == 0
    assert balance_of("ASSET_DISPOSAL", branch) == D("1000")  # book value 10,000 sold for 9,000
    with pytest.raises(ValidationError):
        services.dispose(asset, manager, reason="again")


def test_repair_ticket_flow(branch, asset, make_user, django_capture_on_commit_callbacks):
    tech, nurse = make_user("storekeeper"), make_user("nurse")
    with django_capture_on_commit_callbacks(execute=True):
        ticket = MaintenanceTicket.objects.create(
            branch=branch, asset=asset, description="لا يعمل", takes_out_of_service=True, priority="urgent"
        )
        services.ticket_opened(ticket)
    asset.refresh_from_db()
    assert asset.status == "maintenance"
    assert InAppNotification.objects.filter(user=tech, level="error").exists()
    with pytest.raises(PermissionDenied):
        services.start_ticket(ticket, nurse)
    services.start_ticket(ticket, tech)
    with pytest.raises(ValidationError):
        services.complete_ticket(ticket, tech, "تم", D("300"))  # needs paid_from
    services.complete_ticket(ticket, tech, "تبديل اللوحة", D("300"), "CASH")
    asset.refresh_from_db()
    assert asset.status == "active" and balance_of("MAINTENANCE", branch) == D("300")
    assert balance_of("CASH", branch) == D("-300")


def test_preventive_schedule(branch, asset, make_user):
    tech = make_user("storekeeper")
    asset.next_maintenance = timezone.localdate() + dt.timedelta(days=3)
    asset.save()
    assert tasks.preventive_maintenance_due() == 1
    assert tasks.preventive_maintenance_due() == 0  # one open ticket at a time
    assert InAppNotification.objects.filter(user=tech).count() == 1
    ticket = MaintenanceTicket.objects.get(asset=asset)
    services.complete_ticket(ticket, tech, "معايرة")
    asset.refresh_from_db()
    assert asset.last_maintenance == timezone.localdate()
    assert asset.next_maintenance == timezone.localdate() + dt.timedelta(days=asset.maintenance_interval_days)


def test_asset_pages(admin_client, branch, asset):
    for name in (
        "assets:home",
        "assets:asset_list",
        "assets:ticket_list",
        "assets:depreciation_list",
        "assets:category_list",
    ):
        assert admin_client.get(reverse(name)).status_code == 200, name
    assert admin_client.get(reverse("assets:asset_detail", args=[asset.pk])).status_code == 200
    assert admin_client.get(reverse("assets:depreciation_run")).status_code == 200
    resp = admin_client.get(reverse("assets:register"))
    assert resp["Content-Type"].startswith("application/vnd.openxmlformats")
    assert admin_client.get(reverse("assets:register") + "?export=pdf")["Content-Type"] == "application/pdf"
    assert admin_client.get(reverse("assets:asset_label", args=[asset.pk]))["Content-Type"] == "application/pdf"
    assert admin_client.get("/api/v1/assets/assets/").status_code == 200


def test_asset_create_and_actions_through_views(client_for, branch):
    store, acct, nurse = client_for("storekeeper"), client_for("accountant"), client_for("nurse")
    cat = AssetCategory.objects.get(code="medical")
    resp = store.post(
        reverse("assets:asset_create"),
        {
            "name_ar": "جهاز تخطيط قلب",
            "category": cat.pk,
            "purchase_date": "2026-09-01",
            "in_service_date": "2026-09-01",
            "cost": "8000",
            "salvage_value": "0",
        },
    )
    assert resp.status_code == 302, resp.content[:500]
    a = Asset.objects.get()
    assert a.useful_life_months == 60 and a.next_maintenance == dt.date(2027, 2, 28)
    acct.post(reverse("assets:asset_capitalize", args=[a.pk]), {"paid_from": "AP"})
    assert Asset.objects.get().acquisition_entry is not None
    resp = nurse.get(reverse("assets:ticket_create") + f"?asset={a.pk}")
    assert resp.status_code == 200
    nurse.post(
        reverse("assets:ticket_create"),
        {
            "asset": a.pk,
            "kind": "corrective",
            "priority": "high",
            "description": "شاشة مكسورة",
            "takes_out_of_service": "on",
        },
    )
    t = MaintenanceTicket.objects.get()
    assert t.reported_by == nurse.user and Asset.objects.get().status == "maintenance"
    assert nurse.post(reverse("assets:ticket_action", args=[t.pk, "start"])).status_code == 302
    assert MaintenanceTicket.objects.get().status == "open"  # nurses report, they do not repair
    store.post(
        reverse("assets:ticket_action", args=[t.pk, "complete"]), {"resolution": "تم", "cost": "", "paid_from": ""}
    )
    assert MaintenanceTicket.objects.get().status == "done" and Asset.objects.get().status == "active"
    resp = acct.post(reverse("assets:depreciation_run"), {"year": 2026, "month": 10})
    assert resp.status_code == 302 and DepreciationEntry.objects.get().amount == D("133.33")
