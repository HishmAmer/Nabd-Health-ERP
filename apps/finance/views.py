from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.html import format_html
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.billing.models import Invoice
from apps.core.crud import Action, Column, Crud, badge
from apps.core.exports import pdf_response, xlsx_response

from . import selectors, services
from .forms import AccountForm, CostCenterForm, JournalEntryForm, JournalLineFormSet, ReverseForm, VoucherForm
from .models import Account, CostCenter, FiscalPeriod, JournalEntry, Voucher


def _month_bounds(day):
    start = day.replace(day=1)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, end - timedelta(days=1)


def _range(request):
    today = timezone.localdate()
    start, _end = _month_bounds(today)
    date_from = parse_date(request.GET.get("from") or "") or start
    date_to = parse_date(request.GET.get("to") or "") or today
    return date_from, date_to


class StatusCrud(Crud):
    def render_cell(self, obj, col):
        if col.field == "status":
            return badge(obj.status, obj.get_status_display())
        return super().render_cell(obj, col)


class AccountCrud(Crud):
    model = Account
    namespace = "finance"
    icon = "list-tree"
    form_class = AccountForm
    paginate_by = 200
    columns = [
        Column("code", ltr=True, link=True),
        Column("name_ar"),
        Column("name_en"),
        Column("type"),
        Column("system_key", ltr=True),
        Column("is_postable"),
        Column("is_active"),
    ]
    search_fields = ["code", "name_ar", "name_en", "system_key"]
    filters = ["type", "is_postable", "is_active"]
    ordering = ["code"]
    detail_actions = [Action(_l("Ledger"), "finance:ledger_for", "book-open", perm="finance.view_journalentry")]

    def can_delete(self, request, obj):
        return not obj.lines.exists() and not obj.children.exists() and super().can_delete(request, obj)

    def render_cell(self, obj, col):
        if col.field == "name_ar":
            return format_html(
                '<span style="padding-inline-start:{}rem" class="{}">{}</span>',
                obj.level * 1.25,
                "" if obj.is_postable else "font-semibold",
                obj.name_ar,
            )
        return super().render_cell(obj, col)


class CostCenterCrud(Crud):
    model = CostCenter
    namespace = "finance"
    slug = "costcenter"
    icon = "target"
    form_class = CostCenterForm
    columns = [
        Column("code", ltr=True, link=True),
        Column("name_ar"),
        Column("branch"),
        Column("clinic"),
        Column("is_active"),
    ]
    search_fields = ["code", "name_ar", "name_en"]
    filters = ["branch", "is_active"]
    select_related = ["branch", "clinic"]


class JournalCrud(StatusCrud):
    model = JournalEntry
    namespace = "finance"
    slug = "journal"
    icon = "book-open"
    form_class = JournalEntryForm
    formsets = [(_l("Lines"), JournalLineFormSet)]
    columns = [
        Column("number", ltr=True, link=True),
        Column("date"),
        Column("description"),
        Column("kind"),
        Column("reference", ltr=True),
        Column("total", num=True),
        Column("status"),
    ]
    search_fields = ["number", "description", "reference"]
    filters = ["status", "kind"]
    date_filter = "date"
    ordering = ["-date", "-pk"]
    detail_template = "finance/journal_detail.html"

    def can_edit(self, request, obj):
        return obj.status == "draft" and obj.kind == "manual" and super().can_edit(request, obj)

    def can_delete(self, request, obj):
        return obj.status == "draft" and super().can_delete(request, obj)

    def extra_detail_context(self, request, obj):
        lines = list(obj.lines.select_related("account", "cost_center"))
        return {
            "lines": lines,
            "reverse_form": ReverseForm(request=request),
            "debit": sum(ln.debit for ln in lines),
            "credit": sum(ln.credit for ln in lines),
        }


class VoucherCrud(StatusCrud):
    model = Voucher
    namespace = "finance"
    icon = "receipt-text"
    form_class = VoucherForm
    columns = [
        Column("number", ltr=True, link=True),
        Column("kind"),
        Column("date"),
        Column("party"),
        Column("counter_account"),
        Column("amount", num=True),
        Column("status"),
    ]
    search_fields = ["number", "party", "reference", "description"]
    filters = ["kind", "status", "cash_account"]
    date_filter = "date"
    select_related = ["counter_account", "cash_account"]
    detail_actions = [
        Action(
            _l("Post"),
            "finance:voucher_post",
            "check",
            perm="finance.approve_voucher",
            post=True,
            confirm=_l("Post this voucher to the ledger?"),
            condition=lambda o: o.status == "draft",
        ),
        Action(
            _l("Entry"),
            "finance:voucher_entry",
            "book-open",
            perm="finance.view_journalentry",
            condition=lambda o: o.entry_id,
        ),
    ]

    def can_edit(self, request, obj):
        return obj.status == "draft" and super().can_edit(request, obj)

    def can_delete(self, request, obj):
        return obj.status == "draft" and super().can_delete(request, obj)


class PeriodCrud(StatusCrud):
    model = FiscalPeriod
    namespace = "finance"
    slug = "period"
    icon = "calendar-check"
    allow_edit = allow_delete = False
    fields = ["year", "month"]
    columns = [Column("year", link=True), Column("month"), Column("status"), Column("closed_at"), Column("closed_by")]
    filters = ["status", "year"]
    ordering = ["-year", "-month"]
    detail_actions = [
        Action(
            _l("Close period"),
            "finance:period_close",
            "lock",
            perm="finance.approve_fiscalperiod",
            post=True,
            confirm=_l("No one will be able to post into this month after closing. Continue?"),
            condition=lambda o: o.status == "open",
        ),
        Action(
            _l("Reopen"),
            "finance:period_reopen",
            "lock-open",
            perm="finance.approve_fiscalperiod",
            post=True,
            confirm=_l("Reopen this month for posting?"),
            condition=lambda o: o.status == "closed",
        ),
    ]


def _run(request, fn, ok):
    try:
        result = fn()
        messages.success(request, ok)
        return result
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return None


@login_required
@require_POST
def journal_post(request, pk):
    entry = get_object_or_404(JournalEntry.objects.for_branch(request.branch), pk=pk)
    _run(request, lambda: services.post_draft(entry, request.user), _("Entry posted."))
    return redirect("finance:journal_detail", pk)


@login_required
@permission_required("finance.approve_journalentry", raise_exception=True)
@require_POST
def journal_reverse(request, pk):
    entry = get_object_or_404(JournalEntry.objects.for_branch(request.branch), pk=pk)
    form = ReverseForm(request.POST, request=request)
    if not form.is_valid():
        messages.error(request, _("Enter the reason."))
        return redirect("finance:journal_detail", pk)
    rev = _run(
        request,
        lambda: services.reverse_entry(entry, request.user, reason=form.cleaned_data["reason"]),
        _("Reversal posted."),
    )
    return redirect("finance:journal_detail", rev.pk if rev else pk)


@login_required
@require_POST
def voucher_post(request, pk):
    v = get_object_or_404(Voucher.objects.for_branch(request.branch), pk=pk)
    _run(request, lambda: services.post_voucher(v, request.user), _("Voucher posted."))
    return redirect("finance:voucher_detail", pk)


@login_required
@permission_required("finance.view_journalentry", raise_exception=True)
def voucher_entry(request, pk):
    v = get_object_or_404(Voucher.objects.for_branch(request.branch), pk=pk, entry__isnull=False)
    return redirect("finance:journal_detail", v.entry_id)


@login_required
@require_POST
def period_close(request, pk):
    p = get_object_or_404(FiscalPeriod, pk=pk)
    _run(request, lambda: services.close_period(p, request.user), _("Period closed."))
    return redirect("finance:period_detail", pk)


@login_required
@require_POST
def period_reopen(request, pk):
    p = get_object_or_404(FiscalPeriod, pk=pk)
    _run(request, lambda: services.reopen_period(p, request.user), _("Period reopened."))
    return redirect("finance:period_detail", pk)


# --- dashboard and reports -----------------------------------------------------------------------------------


def _months_back(n):
    today = timezone.localdate().replace(day=1)
    out = []
    for i in range(n - 1, -1, -1):
        y, m = divmod(today.year * 12 + today.month - 1 - i, 12)
        out.append(date(y, m + 1, 1))
    return out


@login_required
@permission_required("finance.view_journalentry", raise_exception=True)
def home(request):
    branch = request.branch
    today = timezone.localdate()
    start, end = _month_bounds(today)
    month = selectors.income_statement(branch, start, end)
    labels, rev, exp = [], [], []
    for m in _months_back(6):
        s, e = _month_bounds(m)
        r = selectors.income_statement(branch, s, e)
        labels.append(m.strftime("%Y-%m"))
        rev.append(float(r["total_revenue"]))
        exp.append(float(r["total_expenses"]))
    chart = {
        "legend": {"top": 0},
        "grid": {"left": 16, "right": 16, "top": 36, "bottom": 28, "containLabel": True},
        "tooltip": {"trigger": "axis"},
        "xAxis": {"type": "category", "data": labels},
        "yAxis": {"type": "value"},
        "series": [
            {"name": _("Revenue"), "type": "bar", "data": rev, "barMaxWidth": 28},
            {"name": _("Expenses"), "type": "bar", "data": exp, "barMaxWidth": 28},
        ],
    }
    ctx = {
        "month": month,
        "cash": selectors.cash_balance(branch),
        "ar_patients": selectors.balance_of("AR_PATIENTS", branch),
        "ar_insurance": selectors.balance_of("AR_INSURANCE", branch),
        "ap": -selectors.balance_of("AP", branch),
        "vat": selectors.vat_return(branch, start, end),
        "recent": JournalEntry.objects.for_branch(branch)
        .filter(status__in=["posted", "draft"])
        .annotate(n=Count("lines"))
        .order_by("-pk")[:10],
        "drafts": JournalEntry.objects.for_branch(branch).filter(status="draft").count()
        + Voucher.objects.for_branch(branch).filter(status="draft").count(),
        "chart": chart,
        "open_period": FiscalPeriod.for_date(today),
    }
    return render(request, "finance/home.html", ctx)


def _export(request, name, headers, rows, template, ctx):
    kind = request.GET.get("export")
    if kind == "xlsx":
        return xlsx_response(name, headers, rows, title=name)
    if kind == "pdf":
        return pdf_response(name, template, ctx, request)
    return None


@login_required
@permission_required("finance.view_journalentry", raise_exception=True)
def trial_balance(request):
    date_from, date_to = _range(request)
    rows, totals = selectors.trial_balance(request.branch, date_from, date_to)
    ctx = {"rows": rows, "totals": totals, "from": date_from, "to": date_to, "title": _("Trial balance")}
    headers = [
        _("Code"),
        _("Account"),
        _("Opening debit"),
        _("Opening credit"),
        _("Debit"),
        _("Credit"),
        _("Closing debit"),
        _("Closing credit"),
    ]
    data = [
        [r["account"].code, r["account"].name, r["od"], r["oc"], r["md"], r["mc"], r["cd"], r["cc"]]
        for r in rows
        if not r["group"]
    ]
    return _export(request, "trial-balance", headers, data, "finance/pdf/trial_balance.html", ctx) or render(
        request, "finance/trial_balance.html", ctx
    )


@login_required
@permission_required("finance.view_journalentry", raise_exception=True)
def ledger(request, pk=None):
    pk = pk or request.GET.get("account")
    acc = get_object_or_404(Account, pk=pk) if pk else None
    date_from, date_to = _range(request)
    ctx = {
        "account": acc,
        "from": date_from,
        "to": date_to,
        "title": _("General ledger"),
        "accounts": Account.objects.filter(is_postable=True).order_by("code"),
    }
    if acc:
        ctx["opening"], ctx["rows"], ctx["closing"] = selectors.ledger(acc, request.branch, date_from, date_to)
        headers = [_("Date"), _("Entry"), _("Description"), _("Debit"), _("Credit"), _("Balance")]
        data = [
            [
                r["line"].entry.date,
                r["line"].entry.number,
                r["line"].description or r["line"].entry.description,
                r["line"].debit,
                r["line"].credit,
                r["balance"],
            ]
            for r in ctx["rows"]
        ]
        resp = _export(request, f"ledger-{acc.code}", headers, data, "finance/pdf/ledger.html", ctx)
        if resp:
            return resp
    return render(request, "finance/ledger.html", ctx)


@login_required
@permission_required("finance.view_journalentry", raise_exception=True)
def income(request):
    date_from, date_to = _range(request)
    cc = CostCenter.objects.filter(pk=request.GET.get("cost_center") or 0).first()
    rep = selectors.income_statement(request.branch, date_from, date_to, cc)
    ctx = {
        "rep": rep,
        "from": date_from,
        "to": date_to,
        "cost_center": cc,
        "title": _("Income statement"),
        "cost_centers": CostCenter.objects.filter(is_active=True),
    }
    rows = (
        [[_("Revenue"), "", ""]]
        + [[r["account"].code, r["account"].name, r["amount"]] for r in rep["revenue"]]
        + [["", _("Total revenue"), rep["total_revenue"]], [_("Expenses"), "", ""]]
        + [[r["account"].code, r["account"].name, r["amount"]] for r in rep["expenses"]]
        + [["", _("Total expenses"), rep["total_expenses"]], ["", _("Net profit"), rep["net"]]]
    )
    return _export(
        request, "income-statement", [_("Code"), _("Account"), _("Amount")], rows, "finance/pdf/income.html", ctx
    ) or render(request, "finance/income.html", ctx)


@login_required
@permission_required("finance.view_journalentry", raise_exception=True)
def balance_sheet(request):
    as_of = parse_date(request.GET.get("to") or "") or timezone.localdate()
    rep = selectors.balance_sheet(request.branch, as_of)
    ctx = {"rep": rep, "to": as_of, "title": _("Balance sheet")}
    rows = []
    for key, label in (("asset", _("Assets")), ("liability", _("Liabilities")), ("equity", _("Equity"))):
        rows.append([label, "", ""])
        rows += [[r["account"].code, r["account"].name, r["amount"]] for r in rep["sections"][key]]
        if key == "equity":
            rows.append(["", _("Profit for the period"), rep["profit"]])
        rows.append(["", _("Total"), rep["totals"][key]])
    return _export(
        request, "balance-sheet", [_("Code"), _("Account"), _("Amount")], rows, "finance/pdf/balance.html", ctx
    ) or render(request, "finance/balance.html", ctx)


@login_required
@permission_required("finance.view_journalentry", raise_exception=True)
def vat(request):
    date_from, date_to = _range(request)
    rep = selectors.vat_return(request.branch, date_from, date_to)
    sales = Invoice.objects.for_branch(request.branch).filter(
        status__in=["issued", "partially_paid", "paid"], issued_at__date__gte=date_from, issued_at__date__lte=date_to
    )
    agg = sales.aggregate(net=Sum("net"), vat=Sum("vat_amount"), total=Sum("total"))
    ctx = {"rep": rep, "sales": agg, "from": date_from, "to": date_to, "title": _("VAT return")}
    return render(request, "finance/vat.html", ctx)
