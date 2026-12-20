import datetime as dt
from decimal import Decimal

import pytest
from django.db.models import Sum
from django.test import Client
from django.urls import reverse

from apps.reports import selectors as sel
from apps.reports.registry import REPORTS


def test_period_bounds_compare_equal_lengths():
    today = dt.date(2026, 5, 20)
    (s, e), (ps, pe) = sel.period_bounds("month", today)
    assert (s, e) == (dt.date(2026, 5, 1), today)
    assert pe == dt.date(2026, 4, 30) and (e - s) == (pe - ps)
    (s, _), (ps, pe) = sel.period_bounds("today", today)
    assert s == today and ps == pe == dt.date(2026, 5, 19)
    assert sel.period_bounds("quarter", today)[0][0] == dt.date(2026, 4, 1)
    assert sel.period_bounds("year", today)[0][0] == dt.date(2026, 1, 1)


@pytest.mark.django_db
def test_report_access_follows_data_permissions(client_for):
    reception = client_for("reception")
    assert reception.get(reverse("reports:report", args=["appointments"])).status_code == 200
    assert reception.get(reverse("reports:report", args=["revenue-services"])).status_code == 403
    assert reception.get(reverse("reports:report", args=["nope"])).status_code == 404
    page = reception.get(reverse("reports:index")).content.decode()
    assert str(REPORTS["appointments"].title) in page and str(REPORTS["revenue-services"].title) not in page


@pytest.mark.django_db
def test_dashboard_without_data_and_for_doctor_without_file(client_for):
    assert client_for("nurse").get(reverse("reports:dashboard")).status_code == 200
    doctor = client_for("doctor")
    resp = doctor.get(reverse("reports:doctor_dashboard"))
    assert resp.status_code == 200 and resp.context["doctor"] is None


@pytest.fixture
def demo(db, monkeypatch):
    """A ten-day demo, built through the same services as production.

    The seed runs in autocommit, where on_commit hooks fire at once; inside the test transaction we make them
    fire at once too, so the test can roll back instead of flushing the reference data loaded by migrations.
    """
    from django.db import transaction

    monkeypatch.setattr(transaction, "on_commit", lambda func, using=None, robust=False: func())
    from apps.core.demo.seed import Seeder

    seeder = Seeder(days=10, patients=24, seed=7, log=lambda *a: None)
    seeder.run()
    return seeder


def _client(username):
    from apps.accounts.models import User

    c = Client()
    c.force_login(User.objects.get(username=username))
    return c


def test_demo_data_is_consistent_and_reports_render(demo, django_assert_max_num_queries):
    from apps.billing.models import Invoice
    from apps.emr.models import Visit
    from apps.finance.models import JournalLine
    from apps.inventory.models import StockBatch

    totals = JournalLine.objects.filter(entry__status="posted").aggregate(d=Sum("debit"), c=Sum("credit"))
    assert totals["d"] == totals["c"] and totals["d"] > 0
    assert Visit.objects.filter(status="signed").count() > 10
    assert not StockBatch.objects.filter(quantity__lt=0).exists()
    paid = Invoice.objects.filter(status="paid")
    assert paid.exists() and all(i.balance == Decimal("0") for i in paid[:20])

    manager = _client("manager")
    with django_assert_max_num_queries(60):
        resp = manager.get(reverse("reports:dashboard"))
    assert resp.status_code == 200 and len(resp.context["kpis"]) == 4
    assert resp.context["kpis"][0]["value"] > 0
    assert manager.get(reverse("reports:dashboard") + "?period=year").status_code == 200

    start = (demo.start).isoformat()
    for code in REPORTS:
        url = reverse("reports:report", args=[code])
        with django_assert_max_num_queries(25):
            page = manager.get(url, {"from": start})
        assert page.status_code == 200, code
        xlsx = manager.get(url, {"from": start, "export": "xlsx"})
        assert xlsx["Content-Type"].startswith("application/vnd.openxmlformats"), code
    rows = REPORTS["revenue-doctors"].rows(None, demo.start, demo.today)
    assert rows and sum(r[2] for r in rows) > 0
    assert manager.get(reverse("reports:report", args=["lab"]), {"export": "pdf"})["Content-Type"] == "application/pdf"

    doctor = _client("doctor")
    assert doctor.get("/").url == reverse("reports:doctor_dashboard")
    day = doctor.get(reverse("reports:doctor_dashboard"))
    assert day.status_code == 200 and day.context["doctor"].user.username == "doctor"


@pytest.mark.django_db
def test_dashboard_api_only_returns_permitted_figures(client_for):
    data = client_for("reception").get("/api/v1/reports/dashboard/", {"period": "week"}).json()
    assert data["period"] == "week"
    assert "appointments" in data["figures"] and "revenue" not in data["figures"]


def test_delta_badge():
    from apps.core.templatetags.nabd import delta

    assert "+25.0%" in delta(125, 100) and "text-success" in delta(125, 100)
    assert "-50.0%" in delta(50, 100) and "text-danger" in delta(50, 100)
    assert "—" in delta(5, 0)
