"""Report catalogue. One class per report; the views render any of them as a table, chart, Excel or PDF."""

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Avg, Count, DecimalField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from . import selectors as sel

MONEY = DecimalField(max_digits=14, decimal_places=2)
ZERO = Decimal("0")


def bi(ar, en):
    return en if get_language() == "en" and en else (ar or en or "—")


def hours(delta):
    return round(delta.total_seconds() / 3600, 1) if delta else None


@dataclass
class Col:
    label: str
    kind: str = "text"  # text, num, money, pct, date
    total: bool = False


class Report:
    code = ""
    title = ""
    group = ""
    perm = ""
    dated = True
    description = ""
    columns: list = []
    # (label column, value column, "bar" | "line" | "hbar") or None
    chart = None

    def rows(self, branch, start, end):
        raise NotImplementedError

    def totals(self, rows):
        if not any(c.total for c in self.columns):
            return None
        out = []
        for i, col in enumerate(self.columns):
            out.append(sum((r[i] or 0) for r in rows) if col.total else "")
        return out


GROUPS = {
    "clinical": _("Patients and clinics"),
    "revenue": _("Revenue and collections"),
    "stock": _("Pharmacy and stores"),
    "hr": _("Staff"),
}


class AppointmentsReport(Report):
    code = "appointments"
    title = _("Appointments by doctor")
    group = "clinical"
    perm = "appointments.view_appointment"
    description = _("Bookings, attendance, no-shows and waiting time.")
    columns = [
        Col(_("Doctor")),
        Col(_("Booked"), "num", True),
        Col(_("Seen"), "num", True),
        Col(_("Walk-in"), "num", True),
        Col(_("No-show"), "num", True),
        Col(_("Cancelled"), "num", True),
        Col(_("No-show rate"), "pct"),
        Col(_("Average wait (min)"), "num"),
    ]
    chart = (0, 2, "hbar")

    def rows(self, branch, start, end):
        qs = (
            sel.appointments(branch, start, end)
            .values("doctor__name_ar", "doctor__name_en")
            .annotate(
                total=Count("id", filter=~Q(status="cancelled")),
                seen=Count("id", filter=Q(status="finished")),
                walk=Count("id", filter=Q(kind="walk_in")),
                ns=Count("id", filter=Q(status="no_show")),
                cancelled=Count("id", filter=Q(status="cancelled")),
                scheduled=Count("id", filter=Q(kind="scheduled")),
                wait=Avg(F("started_at") - F("checked_in_at"), filter=Q(started_at__isnull=False)),
            )
            .order_by("-total")
        )
        return [
            [
                bi(r["doctor__name_ar"], r["doctor__name_en"]),
                r["total"],
                r["seen"],
                r["walk"],
                r["ns"],
                r["cancelled"],
                round(100 * r["ns"] / r["scheduled"], 1) if r["scheduled"] else 0,
                int(r["wait"].total_seconds() // 60) if r["wait"] else None,
            ]
            for r in qs
        ]


class VisitsReport(Report):
    code = "visits"
    title = _("Visits by clinic and doctor")
    group = "clinical"
    perm = "emr.view_visit"
    columns = [Col(_("Clinic")), Col(_("Doctor")), Col(_("Visits"), "num", True), Col(_("Not signed"), "num", True)]
    chart = (1, 2, "hbar")

    def rows(self, branch, start, end):
        qs = (
            sel.visits(branch, start, end)
            .values("clinic__name_ar", "clinic__name_en", "doctor__name_ar", "doctor__name_en")
            .annotate(n=Count("id"), open=Count("id", filter=Q(status="open")))
            .order_by("clinic__name_ar", "-n")
        )
        return [
            [
                bi(r["clinic__name_ar"], r["clinic__name_en"]),
                bi(r["doctor__name_ar"], r["doctor__name_en"]),
                r["n"],
                r["open"],
            ]
            for r in qs
        ]


class PatientsReport(Report):
    code = "patients"
    title = _("New patients by month")
    group = "clinical"
    perm = "patients.view_patient"
    columns = [
        Col(_("Month")),
        Col(_("New patients"), "num", True),
        Col(_("Male"), "num", True),
        Col(_("Female"), "num", True),
    ]
    chart = (0, 1, "bar")

    def rows(self, branch, start, end):
        qs = (
            sel.new_patients(branch, start, end)
            .annotate(m=TruncMonth("created_at"))
            .values("m")
            .annotate(n=Count("id"), male=Count("id", filter=Q(gender="M")), female=Count("id", filter=Q(gender="F")))
            .order_by("m")
        )
        return [[r["m"].strftime("%Y-%m"), r["n"], r["male"], r["female"]] for r in qs]


class LabReport(Report):
    code = "lab"
    title = _("Laboratory workload and turnaround")
    group = "clinical"
    perm = "laboratory.view_laborder"
    description = _("Turnaround is from order to result.")
    columns = [
        Col(_("Test")),
        Col(_("Tests"), "num", True),
        Col(_("Abnormal"), "num", True),
        Col(_("Critical"), "num", True),
        Col(_("Average turnaround (h)"), "num"),
        Col(_("Revenue"), "money", True),
    ]
    chart = (0, 1, "hbar")

    def rows(self, branch, start, end):
        from apps.laboratory.models import LabOrderItem

        lo, hi = sel.span(start, end)
        qs = (
            LabOrderItem.objects.filter(order__created_at__gte=lo, order__created_at__lt=hi)
            .filter(Q(order__branch=branch) if branch is not None else Q())
            .exclude(status="cancelled")
            .values("test__name_ar", "test__name_en")
            .annotate(
                n=Count("id"),
                abnormal=Count("id", filter=~Q(flag="")),
                critical=Count("id", filter=Q(flag__in=["LL", "HH"])),
                tat=Avg(F("resulted_at") - F("order__created_at"), filter=Q(resulted_at__isnull=False)),
                revenue=Sum("price"),
            )
            .order_by("-n")
        )
        return [
            [
                bi(r["test__name_ar"], r["test__name_en"]),
                r["n"],
                r["abnormal"],
                r["critical"],
                hours(r["tat"]),
                r["revenue"] or ZERO,
            ]
            for r in qs
        ]


class RadiologyReport(Report):
    code = "radiology"
    title = _("Imaging workload and turnaround")
    group = "clinical"
    perm = "radiology.view_radorder"
    description = _("Turnaround is from order to verified report.")
    columns = [
        Col(_("Exam")),
        Col(_("Orders"), "num", True),
        Col(_("Reported"), "num", True),
        Col(_("Average turnaround (h)"), "num"),
        Col(_("Revenue"), "money", True),
    ]
    chart = (0, 1, "hbar")

    def rows(self, branch, start, end):
        from apps.radiology.models import RadOrder

        lo, hi = sel.span(start, end)
        qs = (
            RadOrder.objects.for_branch(branch)
            .filter(created_at__gte=lo, created_at__lt=hi)
            .exclude(status="cancelled")
            .values("exam__name_ar", "exam__name_en")
            .annotate(
                n=Count("id"),
                done=Count("id", filter=Q(status="verified")),
                tat=Avg(F("verified_at") - F("created_at"), filter=Q(verified_at__isnull=False)),
                revenue=Sum("price"),
            )
            .order_by("-n")
        )
        return [
            [bi(r["exam__name_ar"], r["exam__name_en"]), r["n"], r["done"], hours(r["tat"]), r["revenue"] or ZERO]
            for r in qs
        ]


def _charge_net():
    return ExpressionWrapper(F("quantity") * F("unit_price") - F("discount"), output_field=MONEY)


class RevenueByServiceReport(Report):
    code = "revenue-services"
    title = _("Revenue by service")
    group = "revenue"
    perm = "reports.view_financial_reports"
    description = _("Billed lines on invoices issued in the period, before VAT.")
    columns = [
        Col(_("Category")),
        Col(_("Code")),
        Col(_("Service")),
        Col(_("Quantity"), "num", True),
        Col(_("Net"), "money", True),
        Col(_("VAT"), "money", True),
        Col(_("Insurers' share"), "money", True),
    ]
    chart = (2, 4, "hbar")

    def rows(self, branch, start, end):
        from apps.billing.models import CATEGORIES, ChargeItem

        labels = dict(CATEGORIES)
        qs = (
            ChargeItem.objects.filter(invoice__in=sel.invoices(branch, start, end), status="billed")
            .values("category", "code", "description")
            .annotate(q=Sum("quantity"), net=Sum(_charge_net()), vat=Sum("vat_amount"), ins=Sum("insurer_amount"))
            .order_by("-net")
        )
        return [
            [
                str(labels.get(r["category"], r["category"])),
                r["code"],
                r["description"],
                r["q"],
                r["net"],
                r["vat"],
                r["ins"],
            ]
            for r in qs
        ]


class RevenueByDoctorReport(Report):
    code = "revenue-doctors"
    title = _("Revenue by doctor")
    group = "revenue"
    perm = "reports.view_financial_reports"
    columns = [
        Col(_("Doctor")),
        Col(_("Patients"), "num", True),
        Col(_("Net"), "money", True),
        Col(_("Commission earned"), "money", True),
    ]
    chart = (0, 2, "hbar")

    def rows(self, branch, start, end):
        from apps.billing.models import ChargeItem
        from apps.hr.models import Commission

        qs = (
            ChargeItem.objects.filter(
                invoice__in=sel.invoices(branch, start, end), status="billed", doctor__isnull=False
            )
            .values("doctor_id", "doctor__name_ar", "doctor__name_en")
            .annotate(p=Count("patient", distinct=True), net=Sum(_charge_net()))
            .order_by("-net")
        )
        commissions = dict(
            Commission.objects.for_branch(branch)
            .filter(date__range=(start, end))
            .values("doctor_id")
            .annotate(a=Sum("amount"))
            .values_list("doctor_id", "a")
        )
        return [
            [bi(r["doctor__name_ar"], r["doctor__name_en"]), r["p"], r["net"], commissions.get(r["doctor_id"]) or ZERO]
            for r in qs
        ]


class CollectionsReport(Report):
    code = "collections"
    title = _("Daily collections")
    group = "revenue"
    perm = "billing.view_payment"
    description = _("Money received at the cashier by method, less refunds paid out.")
    columns = [
        Col(_("Date"), "date"),
        Col(_("Cash"), "money", True),
        Col(_("Card"), "money", True),
        Col(_("Transfer"), "money", True),
        Col(_("Wallet"), "money", True),
        Col(_("Refunds"), "money", True),
        Col(_("Net"), "money", True),
    ]
    chart = (0, 6, "bar")

    def rows(self, branch, start, end):
        from apps.billing.models import Payment, Refund

        lo, hi = sel.span(start, end)
        tz = timezone.get_current_timezone()
        days = {}
        for p in (
            Payment.objects.for_branch(branch)
            .filter(created_at__gte=lo, created_at__lt=hi)
            .values("created_at", "method", "amount")
        ):
            day = days.setdefault(
                p["created_at"].astimezone(tz).date(),
                dict.fromkeys(("cash", "card", "transfer", "wallet", "refund"), ZERO),
            )
            day[p["method"]] += p["amount"]
        for r in (
            Refund.objects.for_branch(branch)
            .filter(status="paid", paid_at__gte=lo, paid_at__lt=hi)
            .values("paid_at", "amount")
        ):
            day = days.setdefault(
                r["paid_at"].astimezone(tz).date(),
                dict.fromkeys(("cash", "card", "transfer", "wallet", "refund"), ZERO),
            )
            day["refund"] += r["amount"]
        rows = []
        for d in sorted(days):
            v = days[d]
            received = v["cash"] + v["card"] + v["transfer"] + v["wallet"]
            rows.append([d, v["cash"], v["card"], v["transfer"], v["wallet"], v["refund"], received - v["refund"]])
        return rows


class InsuranceReport(Report):
    code = "insurance"
    title = _("Insurance by company")
    group = "revenue"
    perm = "reports.view_financial_reports"
    description = _("Insured invoices issued in the period, and claims whose period starts in it.")
    columns = [
        Col(_("Insurance company")),
        Col(_("Invoices"), "num", True),
        Col(_("Insurers' share"), "money", True),
        Col(_("Claimed"), "money", True),
        Col(_("Approved"), "money", True),
        Col(_("Paid"), "money", True),
        Col(_("Outstanding"), "money", True),
    ]
    chart = (0, 2, "hbar")

    def rows(self, branch, start, end):
        from apps.billing.models import Claim, InsuranceCompany

        inv = {
            r["policy__plan__company"]: r
            for r in sel.invoices(branch, start, end)
            .filter(kind="insurance")
            .values("policy__plan__company")
            .annotate(n=Count("id"), share=Sum("insurer_share"))
        }
        claims = {
            r["company"]: r
            for r in Claim.objects.for_branch(branch)
            .filter(period_from__range=(start, end))
            .values("company")
            .annotate(c=Sum("claimed_amount"), a=Sum("approved_amount"), p=Sum("paid_amount"))
        }
        rows = []
        for company in InsuranceCompany.objects.filter(pk__in=set(inv) | set(claims)).order_by("name_ar"):
            i, c = inv.get(company.pk, {}), claims.get(company.pk, {})
            claimed, paid = c.get("c") or ZERO, c.get("p") or ZERO
            rows.append(
                [company.name, i.get("n", 0), i.get("share") or ZERO, claimed, c.get("a") or ZERO, paid, claimed - paid]
            )
        return rows


class AgingReport(Report):
    code = "aging"
    title = _("Patient balances by age")
    group = "revenue"
    perm = "reports.view_financial_reports"
    dated = False
    description = _("Unpaid patient share on issued invoices, by days since issue.")
    columns = [
        Col(_("Invoice")),
        Col(_("Patient")),
        Col(_("Issued"), "date"),
        Col(_("0–30 days"), "money", True),
        Col(_("31–60 days"), "money", True),
        Col(_("61–90 days"), "money", True),
        Col(_("Over 90 days"), "money", True),
    ]

    def rows(self, branch, start, end):
        from apps.billing.models import Invoice

        today = timezone.localdate()
        rows = []
        qs = (
            Invoice.objects.for_branch(branch)
            .filter(status__in=["issued", "partially_paid"])
            .select_related("patient")
            .order_by("issued_at")
        )
        for inv in qs:
            balance = inv.balance
            if balance <= 0:
                continue
            issued = timezone.localtime(inv.issued_at).date() if inv.issued_at else today
            age = (today - issued).days
            bucket = 0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3
            amounts = [ZERO] * 4
            amounts[bucket] = balance
            rows.append([inv.number, inv.customer, issued, *amounts])
        return rows


class PharmacySalesReport(Report):
    code = "pharmacy-sales"
    title = _("Pharmacy sales and margin")
    group = "stock"
    perm = "reports.view_financial_reports"
    description = _("Prescription and counter sales, net of returns, before VAT.")
    columns = [
        Col(_("Item")),
        Col(_("Quantity"), "num", True),
        Col(_("Sales"), "money", True),
        Col(_("Cost"), "money", True),
        Col(_("Margin"), "money", True),
        Col(_("Margin %"), "pct"),
    ]
    chart = (0, 2, "hbar")

    def rows(self, branch, start, end):
        from apps.pharmacy.models import DispenseLine

        lo, hi = sel.span(start, end)
        qty = F("quantity") - F("returned_quantity")
        qs = (
            DispenseLine.objects.filter(dispense__created_at__gte=lo, dispense__created_at__lt=hi)
            .filter(Q(dispense__branch=branch) if branch is not None else Q())
            .values("item__name_ar", "item__name_en")
            .annotate(
                q=Sum(qty),
                sales=Sum(ExpressionWrapper(qty * F("unit_price"), output_field=MONEY)),
                cost=Sum(ExpressionWrapper(qty * F("unit_cost"), output_field=MONEY)),
            )
            .filter(q__gt=0)
            .order_by("-sales")
        )
        rows = []
        for r in qs:
            sales, cost = (r["sales"] or ZERO).quantize(Decimal("0.01")), (r["cost"] or ZERO).quantize(Decimal("0.01"))
            margin = sales - cost
            rows.append(
                [
                    bi(r["item__name_ar"], r["item__name_en"]),
                    r["q"],
                    sales,
                    cost,
                    margin,
                    round(100 * margin / sales, 1) if sales else 0,
                ]
            )
        return rows


class StockValueReport(Report):
    code = "stock-value"
    title = _("Stock on hand and value")
    group = "stock"
    perm = "inventory.view_item"
    dated = False
    columns = [
        Col(_("Code")),
        Col(_("Item")),
        Col(_("Unit")),
        Col(_("On hand"), "num"),
        Col(_("Reorder level"), "num"),
        Col(_("Average cost"), "money"),
        Col(_("Value"), "money", True),
    ]

    def rows(self, branch, start, end):
        from apps.inventory.selectors import stock_levels

        return [
            [
                i.sku,
                i.name,
                str(i.unit),
                i.on_hand,
                i.reorder_level,
                i.avg_cost,
                (i.stock_value or ZERO).quantize(Decimal("0.01")),
            ]
            for i in stock_levels(branch).filter(on_hand__gt=0).order_by("-stock_value")
        ]


class ExpiryReport(Report):
    code = "expiry"
    title = _("Batches near expiry")
    group = "stock"
    perm = "inventory.view_item"
    dated = False
    description = _("Batches in stock that expire within 90 days, or already have.")
    columns = [
        Col(_("Item")),
        Col(_("Batch")),
        Col(_("Store")),
        Col(_("Expiry"), "date"),
        Col(_("Days left"), "num"),
        Col(_("Quantity"), "num"),
        Col(_("Value at cost"), "money", True),
    ]

    def rows(self, branch, start, end):
        from apps.inventory.selectors import near_expiry

        today = timezone.localdate()
        return [
            [
                b.item.name,
                b.batch_no,
                str(b.warehouse),
                b.expiry_date,
                (b.expiry_date - today).days,
                b.quantity,
                (b.quantity * b.unit_cost).quantize(Decimal("0.01")),
            ]
            for b in near_expiry(branch)
        ]


class LicensesReport(Report):
    code = "licenses"
    title = _("Professional licences")
    group = "hr"
    perm = "hr.view_employee"
    dated = False
    description = _("Active staff whose licence expires within 90 days, or already has.")
    columns = [
        Col(_("Employee")),
        Col(_("Job")),
        Col(_("Licence number")),
        Col(_("Expiry"), "date"),
        Col(_("Days left"), "num"),
    ]

    def rows(self, branch, start, end):
        from apps.hr.models import Employee

        today = timezone.localdate()
        qs = (
            Employee.objects.for_branch(branch)
            .filter(status="active", license_expiry__isnull=False, license_expiry__lte=today + dt.timedelta(days=90))
            .select_related("job_title")
            .order_by("license_expiry")
        )
        return [
            [
                e.display_name,
                str(e.job_title or e.get_kind_display()),
                e.license_number,
                e.license_expiry,
                (e.license_expiry - today).days,
            ]
            for e in qs
        ]


class CommissionsReport(Report):
    code = "commissions"
    title = _("Doctor commissions")
    group = "hr"
    perm = "reports.view_financial_reports"
    columns = [
        Col(_("Doctor")),
        Col(_("Lines"), "num", True),
        Col(_("Base"), "money", True),
        Col(_("Commission"), "money", True),
    ]
    chart = (0, 3, "hbar")

    def rows(self, branch, start, end):
        from apps.hr.models import Commission

        qs = (
            Commission.objects.for_branch(branch)
            .filter(date__range=(start, end))
            .values("doctor__name_ar", "doctor__name_en")
            .annotate(n=Count("id", filter=Q(is_reversal=False)), base=Sum("base"), amount=Sum("amount"))
            .order_by("-amount")
        )
        return [[bi(r["doctor__name_ar"], r["doctor__name_en"]), r["n"], r["base"], r["amount"]] for r in qs]


REPORTS = {
    r.code: r
    for r in (
        AppointmentsReport(),
        VisitsReport(),
        PatientsReport(),
        LabReport(),
        RadiologyReport(),
        RevenueByServiceReport(),
        RevenueByDoctorReport(),
        CollectionsReport(),
        InsuranceReport(),
        AgingReport(),
        PharmacySalesReport(),
        StockValueReport(),
        ExpiryReport(),
        LicensesReport(),
        CommissionsReport(),
    )
}


def visible_reports(user):
    return [r for r in REPORTS.values() if user.has_perm(r.perm)]
