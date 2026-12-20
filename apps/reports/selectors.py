"""Read-only aggregates for dashboards. Every function takes ``branch`` (None means all branches)."""

import datetime as dt
from decimal import Decimal

from django.db.models import Count, DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncDate, TruncMonth
from django.utils import timezone

ZERO = Decimal("0")
MONEY = DecimalField(max_digits=14, decimal_places=2)
PERIODS = ("today", "week", "month", "quarter", "year")


def span(start, end):
    """Aware datetimes covering whole days [start, end], so range filters can use the datetime index."""
    tz = timezone.get_current_timezone()
    lo = timezone.make_aware(dt.datetime.combine(start, dt.time.min), tz)
    hi = timezone.make_aware(dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min), tz)
    return lo, hi


def period_bounds(period, today=None):
    """Current period and the previous one of the same length, for KPI deltas."""
    today = today or timezone.localdate()
    if period == "today":
        start = today
    elif period == "week":
        start = today - dt.timedelta(days=6)
    elif period == "quarter":
        start = today.replace(month=(today.month - 1) // 3 * 3 + 1, day=1)
    elif period == "year":
        start = today.replace(month=1, day=1)
    else:
        start = today.replace(day=1)
    length = (today - start).days
    prev_end = start - dt.timedelta(days=1)
    return (start, today), (prev_end - dt.timedelta(days=length), prev_end)


def _sum(qs, field):
    return qs.aggregate(v=Coalesce(Sum(field), Value(ZERO), output_field=MONEY))["v"]


def invoices(branch, start, end):
    from apps.billing.models import Invoice

    lo, hi = span(start, end)
    return (
        Invoice.objects.for_branch(branch)
        .filter(issued_at__gte=lo, issued_at__lt=hi)
        .exclude(status__in=["draft", "cancelled"])
    )


def revenue(branch, start, end):
    return _sum(invoices(branch, start, end), "net")


def collections(branch, start, end):
    from apps.billing.models import Payment, Refund

    lo, hi = span(start, end)
    paid = _sum(Payment.objects.for_branch(branch).filter(created_at__gte=lo, created_at__lt=hi), "amount")
    refunded = _sum(Refund.objects.for_branch(branch).filter(status="paid", paid_at__gte=lo, paid_at__lt=hi), "amount")
    return paid - refunded


def visits(branch, start, end):
    from apps.emr.models import Visit

    lo, hi = span(start, end)
    return Visit.objects.for_branch(branch).filter(started_at__gte=lo, started_at__lt=hi)


def new_patients(branch, start, end):
    from apps.patients.models import Patient

    lo, hi = span(start, end)
    qs = Patient.objects.filter(created_at__gte=lo, created_at__lt=hi, merged_into__isnull=True)
    return qs.filter(registered_branch=branch) if branch is not None else qs


def appointments(branch, start, end):
    from apps.appointments.models import Appointment

    lo, hi = span(start, end)
    return Appointment.objects.for_branch(branch).filter(start__gte=lo, start__lt=hi)


def appointment_stats(branch, start, end):
    from apps.appointments.selectors import average_wait_minutes, no_show_rate

    qs = appointments(branch, start, end)
    return {
        "total": qs.exclude(status="cancelled").count(),
        "no_show_rate": no_show_rate(qs),
        "wait": average_wait_minutes(qs),
    }


def revenue_series(branch, start, end):
    """Daily points for up to ~2 months, monthly beyond that."""
    monthly = (end - start).days > 62
    trunc = TruncMonth if monthly else TruncDate
    rows = (
        invoices(branch, start, end)
        .annotate(p=trunc("issued_at"))
        .values("p")
        .annotate(net=Sum("net"), paid=Sum("paid_amount"))
        .order_by("p")
    )
    data = {(r["p"].date() if isinstance(r["p"], dt.datetime) else r["p"]): r for r in rows}
    labels, net, paid = [], [], []
    cursor = start.replace(day=1) if monthly else start
    while cursor <= end:
        r = data.get(cursor, {})
        labels.append(cursor.strftime("%Y-%m" if monthly else "%m-%d"))
        net.append(float(r.get("net") or 0))
        paid.append(float(r.get("paid") or 0))
        if monthly:
            cursor = (cursor.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        else:
            cursor += dt.timedelta(days=1)
    return labels, net, paid


def visits_by_clinic(branch, start, end, limit=8):
    return list(
        visits(branch, start, end)
        .values("clinic__name_ar", "clinic__name_en")
        .annotate(n=Count("id"))
        .order_by("-n")[:limit]
    )


def revenue_by_category(branch, start, end):
    from apps.billing.models import ChargeItem

    rows = (
        ChargeItem.objects.filter(invoice__in=invoices(branch, start, end), status="billed")
        .values("category")
        .annotate(net=Sum(F("quantity") * F("unit_price") - F("discount"), output_field=MONEY))
        .order_by("-net")
    )
    return list(rows)


def top_doctors(branch, start, end, limit=6):
    from apps.billing.models import ChargeItem

    return list(
        ChargeItem.objects.filter(invoice__in=invoices(branch, start, end), status="billed", doctor__isnull=False)
        .values("doctor_id", "doctor__name_ar", "doctor__name_en")
        .annotate(
            net=Sum(F("quantity") * F("unit_price") - F("discount"), output_field=MONEY),
            patients=Count("patient", distinct=True),
        )
        .order_by("-net")[:limit]
    )


def attention(user, branch):
    """Counts of work waiting on someone, limited to what this user may see. (label, count, url, tone)."""
    from django.urls import reverse
    from django.utils.translation import gettext as _

    items = []
    today = timezone.localdate()

    def add(perm, label, count_fn, url, tone="warning"):
        if user.has_perm(perm):
            n = count_fn()
            if n:
                items.append({"label": label, "count": n, "url": url, "tone": tone})

    from apps.appointments.models import Appointment
    from apps.assets.models import MaintenanceTicket
    from apps.billing.models import Claim, Invoice, Refund
    from apps.hr.models import Employee, LeaveRequest
    from apps.inventory import selectors as inv
    from apps.laboratory.models import LabOrder, LabOrderItem
    from apps.radiology.models import RadOrder

    add(
        "appointments.view_appointment",
        _("Patients waiting now"),
        lambda: Appointment.objects.for_branch(branch).filter(start__date=today, status="arrived").count(),
        reverse("appointments:queue"),
        "info",
    )
    add(
        "laboratory.view_laborder",
        _("Critical lab values not yet verified"),
        lambda: LabOrderItem.objects.filter(order__in=LabOrder.objects.for_branch(branch), flag__in=["LL", "HH"])
        .exclude(status__in=["verified", "cancelled"])
        .count(),
        reverse("laboratory:worklist"),
        "danger",
    )
    add(
        "laboratory.view_laborder",
        _("Lab orders in progress"),
        lambda: LabOrder.objects.for_branch(branch).filter(status__in=["collected", "received", "in_progress"]).count(),
        reverse("laboratory:worklist"),
        "info",
    )
    add(
        "radiology.view_radorder",
        _("Imaging waiting for a report"),
        lambda: RadOrder.objects.for_branch(branch).filter(status__in=["performed", "reported"]).count(),
        reverse("radiology:worklist"),
        "info",
    )
    add(
        "inventory.view_item",
        _("Items at or below reorder level"),
        lambda: inv.low_stock(branch).count(),
        reverse("inventory:home"),
    )
    add(
        "inventory.view_item",
        _("Batches expiring within 90 days"),
        lambda: inv.near_expiry(branch).count(),
        reverse("inventory:home"),
    )
    add(
        "billing.approve_refund",
        _("Refunds awaiting approval"),
        lambda: Refund.objects.for_branch(branch).filter(status="requested").count(),
        reverse("billing:refund_list") + "?status=requested",
    )
    add(
        "billing.view_invoice",
        _("Invoices with a balance due"),
        lambda: Invoice.objects.for_branch(branch)
        .filter(status__in=["issued", "partially_paid"], patient_share__gt=F("paid_amount") - F("refunded_amount"))
        .count(),
        reverse("billing:invoice_list") + "?status=issued",
        "info",
    )
    add(
        "billing.view_claim",
        _("Insurance claims not yet settled"),
        lambda: Claim.objects.for_branch(branch).filter(status__in=["draft", "submitted", "responded"]).count(),
        reverse("billing:claim_list"),
        "info",
    )
    add(
        "hr.approve_leaverequest",
        _("Leave requests to decide"),
        lambda: LeaveRequest.objects.filter(status="pending")
        .filter(Q(employee__branch=branch) if branch is not None else Q())
        .exclude(employee__user=user)
        .count(),
        reverse("hr:leaverequest_list") + "?status=pending",
    )
    add(
        "hr.view_employee",
        _("Professional licences expiring within 60 days"),
        lambda: Employee.objects.for_branch(branch)
        .filter(status="active", license_expiry__lte=today + dt.timedelta(days=60))
        .count(),
        reverse("hr:employee_list"),
        "danger",
    )
    add(
        "assets.view_maintenanceticket",
        _("Open maintenance tickets"),
        lambda: MaintenanceTicket.objects.filter(status__in=["open", "in_progress"])
        .filter(Q(asset__branch=branch) if branch is not None else Q())
        .count(),
        reverse("assets:ticket_list"),
    )
    return items
