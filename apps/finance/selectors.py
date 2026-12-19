"""Financial reports read straight from posted journal lines."""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce

from .models import Account, JournalLine

ZERO = Decimal("0")


def _lines(branch=None, date_from=None, date_to=None, cost_center=None):
    qs = JournalLine.objects.filter(entry__status__in=["posted", "reversed"])
    if branch is not None:
        qs = qs.filter(entry__branch=branch)
    if date_from:
        qs = qs.filter(entry__date__gte=date_from)
    if date_to:
        qs = qs.filter(entry__date__lte=date_to)
    if cost_center is not None:
        qs = qs.filter(cost_center=cost_center)
    return qs


def _sums(qs):
    rows = qs.values("account").annotate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    return {r["account"]: (r["d"], r["c"]) for r in rows}


def _rollup(accounts, sums):
    """Totals per account including children, keyed by account id: (debit, credit)."""
    totals = defaultdict(lambda: [ZERO, ZERO])
    parents = {a.pk: a.parent_id for a in accounts}
    for acc_id, (d, c) in sums.items():
        node = acc_id
        while node is not None:
            totals[node][0] += d
            totals[node][1] += c
            node = parents.get(node)
    return totals


def trial_balance(branch=None, date_from=None, date_to=None):
    """Opening (before date_from), movement in the period and closing, per account with group totals."""
    accounts = list(Account.objects.order_by("code"))
    opening = (
        _rollup(accounts, _sums(_lines(branch, None, None).filter(entry__date__lt=date_from)))
        if date_from
        else defaultdict(lambda: [ZERO, ZERO])
    )
    movement = _rollup(accounts, _sums(_lines(branch, date_from, date_to)))
    rows, totals = [], {"od": ZERO, "oc": ZERO, "md": ZERO, "mc": ZERO, "cd": ZERO, "cc": ZERO}
    for a in accounts:
        o = opening[a.pk][0] - opening[a.pk][1]
        md, mc = movement[a.pk]
        close = o + md - mc
        if not (o or md or mc):
            continue
        row = {
            "account": a,
            "od": max(o, ZERO),
            "oc": max(-o, ZERO),
            "md": md,
            "mc": mc,
            "cd": max(close, ZERO),
            "cc": max(-close, ZERO),
            "group": not a.is_postable,
        }
        rows.append(row)
        if a.is_postable:
            for k in totals:
                totals[k] += row[k]
    return rows, totals


def ledger(account, branch=None, date_from=None, date_to=None):
    base = _lines(branch).filter(account=account)
    opening = ZERO
    if date_from:
        agg = base.filter(entry__date__lt=date_from).aggregate(
            d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO)
        )
        opening = agg["d"] - agg["c"]
    rows, balance = [], opening
    for ln in (
        _lines(branch, date_from, date_to)
        .filter(account=account)
        .select_related("entry", "cost_center")
        .order_by("entry__date", "entry_id", "pk")
    ):
        balance += ln.debit - ln.credit
        rows.append({"line": ln, "balance": balance})
    return opening, rows, balance


def income_statement(branch=None, date_from=None, date_to=None, cost_center=None):
    sums = _sums(_lines(branch, date_from, date_to, cost_center).filter(account__type__in=["revenue", "expense"]))
    accounts = {a.pk: a for a in Account.objects.filter(pk__in=sums)}
    revenue, expenses = [], []
    for acc_id, (d, c) in sorted(sums.items(), key=lambda kv: accounts[kv[0]].code):
        acc = accounts[acc_id]
        if acc.type == "revenue":
            revenue.append({"account": acc, "amount": c - d})
        else:
            expenses.append({"account": acc, "amount": d - c})
    total_rev = sum((r["amount"] for r in revenue), ZERO)
    total_exp = sum((r["amount"] for r in expenses), ZERO)
    return {
        "revenue": revenue,
        "expenses": expenses,
        "total_revenue": total_rev,
        "total_expenses": total_exp,
        "net": total_rev - total_exp,
    }


def balance_sheet(branch=None, as_of=None):
    sums = _sums(_lines(branch, None, as_of))
    accounts = {a.pk: a for a in Account.objects.filter(pk__in=sums)}
    sections = {"asset": [], "liability": [], "equity": []}
    profit = ZERO
    for acc_id, (d, c) in sorted(sums.items(), key=lambda kv: accounts[kv[0]].code):
        acc = accounts[acc_id]
        if acc.type in ("revenue", "expense"):
            profit += c - d
            continue
        amount = d - c if acc.type == "asset" else c - d
        if amount:
            sections[acc.type].append({"account": acc, "amount": amount})
    totals = {k: sum((r["amount"] for r in v), ZERO) for k, v in sections.items()}
    totals["equity"] += profit
    return {
        "sections": sections,
        "profit": profit,
        "totals": totals,
        "balanced": totals["asset"] == totals["liability"] + totals["equity"],
    }


def vat_return(branch=None, date_from=None, date_to=None):
    qs = _lines(branch, date_from, date_to)
    out = qs.filter(account__system_key="VAT_OUTPUT").aggregate(
        d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO)
    )
    inp = qs.filter(account__system_key="VAT_INPUT").aggregate(
        d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO)
    )
    output_vat, input_vat = out["c"] - out["d"], inp["d"] - inp["c"]
    return {"output": output_vat, "input": input_vat, "net": output_vat - input_vat}


def balance_of(key, branch=None, as_of=None):
    agg = (
        _lines(branch, None, as_of)
        .filter(account__system_key=key)
        .aggregate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    return agg["d"] - agg["c"]


def cash_balance(branch=None):
    agg = (
        _lines(branch)
        .filter(Q(account__system_key__in=["CASH", "BANK", "CARD", "WALLET"]))
        .aggregate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    return agg["d"] - agg["c"]
