import datetime as dt

from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l

from apps.core.exports import pdf_response, xlsx_response

from . import selectors as sel
from .registry import GROUPS, REPORTS, visible_reports

PERIOD_LABELS = {
    "today": _l("Today"),
    "week": _l("Last 7 days"),
    "month": _l("This month"),
    "quarter": _l("This quarter"),
    "year": _l("This year"),
}


def _bar(labels, series, horizontal=False):
    cat = {"type": "category", "data": labels}
    val = {"type": "value"}
    return {
        "tooltip": {"trigger": "axis"},
        "xAxis": val if horizontal else cat,
        "yAxis": {**cat, "inverse": True} if horizontal else val,
        "series": [{"type": "bar", "barMaxWidth": 24, **s} for s in series],
    }


@login_required
def dashboard(request):
    user, branch = request.user, request.branch
    period = request.GET.get("period") if request.GET.get("period") in sel.PERIODS else "month"
    (start, end), (pstart, pend) = sel.period_bounds(period)
    ctx = {
        "period": period,
        "periods": [(k, PERIOD_LABELS[k]) for k in sel.PERIODS],
        "start": start,
        "end": end,
        "attention": sel.attention(user, branch),
        "kpis": [],
        "charts": {},
    }
    kpis = ctx["kpis"]
    if user.has_perm("reports.view_financial_reports"):
        kpis.append(
            {
                "label": _("Revenue"),
                "value": sel.revenue(branch, start, end),
                "previous": sel.revenue(branch, pstart, pend),
                "money": True,
                "hint": _("Before VAT"),
            }
        )
    if user.has_perm("reports.view_financial_reports"):
        kpis.append(
            {
                "label": _("Collections"),
                "value": sel.collections(branch, start, end),
                "previous": sel.collections(branch, pstart, pend),
                "money": True,
                "hint": _("Less refunds"),
            }
        )
    if user.has_perm("emr.view_visit"):
        kpis.append(
            {
                "label": _("Visits"),
                "value": sel.visits(branch, start, end).count(),
                "previous": sel.visits(branch, pstart, pend).count(),
            }
        )
    if user.has_perm("patients.view_patient"):
        kpis.append(
            {
                "label": _("New patients"),
                "value": sel.new_patients(branch, start, end).count(),
                "previous": sel.new_patients(branch, pstart, pend).count(),
            }
        )
    if user.has_perm("appointments.view_appointment"):
        stats = sel.appointment_stats(branch, start, end)
        ctx["appointments"] = stats
        if len(kpis) < 4:
            kpis.append(
                {
                    "label": _("Appointments"),
                    "value": stats["total"],
                    "previous": sel.appointment_stats(branch, pstart, pend)["total"],
                }
            )
    charts = ctx["charts"]
    if user.has_perm("reports.view_financial_reports"):
        labels, net, paid = sel.revenue_series(branch, start, end)
        charts["revenue"] = {
            "legend": {"top": 0},
            "tooltip": {"trigger": "axis"},
            "xAxis": {"type": "category", "data": labels, "boundaryGap": False},
            "yAxis": {"type": "value"},
            "series": [
                {"name": _("Invoiced"), "type": "line", "data": net, "smooth": True, "showSymbol": len(labels) < 20},
                {"name": _("Paid by patients"), "type": "line", "data": paid, "smooth": True, "showSymbol": False},
            ],
        }
        from apps.billing.models import CATEGORIES

        names = dict(CATEGORIES)
        cats = sel.revenue_by_category(branch, start, end)
        charts["categories"] = _bar(
            [str(names.get(c["category"], c["category"])) for c in cats],
            [{"name": _("Net"), "data": [float(c["net"] or 0) for c in cats]}],
            horizontal=True,
        )
        ctx["doctors"] = sel.top_doctors(branch, start, end)
    if user.has_perm("emr.view_visit"):
        clinics = sel.visits_by_clinic(branch, start, end)
        charts["clinics"] = _bar(
            [
                c["clinic__name_en"] if request.LANGUAGE_CODE == "en" and c["clinic__name_en"] else c["clinic__name_ar"]
                for c in clinics
            ],
            [{"name": _("Visits"), "data": [c["n"] for c in clinics]}],
            horizontal=True,
        )
    ctx["reports"] = visible_reports(user)[:6]
    return render(request, "reports/dashboard.html", ctx)


@login_required
@permission_required("emr.view_visit", raise_exception=True)
def doctor_dashboard(request):
    doctor = getattr(request.user, "employee", None)
    if doctor is None:
        return render(request, "reports/doctor.html", {"doctor": None}, status=200)
    from apps.appointments.models import Appointment
    from apps.emr.models import Visit
    from apps.hr.models import Commission
    from apps.laboratory.models import LabOrder
    from apps.radiology.models import RadOrder

    today = timezone.localdate()
    month_start = today.replace(day=1)
    schedule = (
        Appointment.objects.filter(doctor=doctor, start__date=today)
        .exclude(status="cancelled")
        .select_related("patient", "clinic")
        .order_by("start")
    )
    unsigned = Visit.objects.filter(doctor=doctor, status="open").select_related("patient").order_by("started_at")
    week_ago = timezone.now() - dt.timedelta(days=7)
    results = sorted(
        [
            *LabOrder.objects.filter(doctor=doctor, status="verified", verified_at__gte=week_ago)
            .select_related("patient")
            .order_by("-verified_at")[:10],
            *RadOrder.objects.filter(doctor=doctor, status="verified", verified_at__gte=week_ago)
            .select_related("patient", "exam")
            .order_by("-verified_at")[:10],
        ],
        key=lambda o: o.verified_at,
        reverse=True,
    )[:10]
    lo, hi = sel.span(month_start, today)
    counts = dict.fromkeys(("booked", "confirmed", "arrived", "in_consultation", "finished", "no_show"), 0)
    for a in schedule:
        counts[a.status] = counts.get(a.status, 0) + 1
    ctx = {
        "doctor": doctor,
        "today": today,
        "schedule": schedule,
        "waiting": counts["arrived"],
        "seen": counts["finished"],
        "remaining": counts["booked"] + counts["confirmed"] + counts["arrived"] + counts["in_consultation"],
        "unsigned": unsigned,
        "results": results,
        "month_visits": Visit.objects.filter(doctor=doctor, started_at__gte=lo, started_at__lt=hi).count(),
        "month_commission": sum(
            c.amount for c in Commission.objects.filter(doctor=doctor, date__range=(month_start, today)).only("amount")
        ),
    }
    return render(request, "reports/doctor.html", ctx)


@login_required
def index(request):
    reports = visible_reports(request.user)
    groups = [(label, [r for r in reports if r.group == key]) for key, label in GROUPS.items()]
    groups = [(label, items) for label, items in groups if items]
    finance = request.user.has_perm("finance.view_journalentry")
    if not groups and not finance:
        raise PermissionDenied
    return render(request, "reports/index.html", {"groups": groups, "finance": finance})


def _dates(request):
    today = timezone.localdate()
    start = parse_date(request.GET.get("from") or "") or today.replace(day=1)
    end = parse_date(request.GET.get("to") or "") or today
    if start > end:
        start, end = end, start
    return start, end


def _cell(value, kind):
    if value is None or value == "":
        return "—" if kind != "text" else value
    if kind == "date" and hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return value


@login_required
def report(request, code):
    rep = REPORTS.get(code)
    if rep is None:
        raise Http404
    if not request.user.has_perm(rep.perm):
        raise PermissionDenied
    start, end = _dates(request)
    rows = rep.rows(request.branch, start, end)
    totals = rep.totals(rows)
    headers = [str(c.label) for c in rep.columns]
    title = str(rep.title)
    kind = request.GET.get("export")
    if kind == "xlsx":
        data = [[_cell(v, c.kind) for v, c in zip(r, rep.columns, strict=True)] for r in rows]
        if totals:
            data.append([_("Total") if i == 0 else v for i, v in enumerate(totals)])
        return xlsx_response(f"{code}-{start:%Y%m%d}-{end:%Y%m%d}", headers, data, title=title[:31])
    ctx = {
        "report": rep,
        "rows": rows,
        "totals": totals,
        "start": start,
        "end": end,
        "columns": rep.columns,
        "title": title,
    }
    if kind == "pdf":
        return pdf_response(f"{code}-{start:%Y%m%d}", "reports/pdf/report.html", ctx, request)
    if rep.chart and rows:
        label_i, value_i, style = rep.chart
        top = sorted(rows, key=lambda r: r[value_i] or 0, reverse=True)[:12] if style == "hbar" else rows
        ctx["chart"] = _bar(
            [str(_cell(r[label_i], rep.columns[label_i].kind)) for r in top],
            [{"name": str(rep.columns[value_i].label), "data": [float(r[value_i] or 0) for r in top]}],
            horizontal=style == "hbar",
        )
        ctx["chart_height"] = max(220, 28 * len(top) + 60) if style == "hbar" else 280
    return render(request, "reports/report.html", ctx)
