"""Double-entry posting: every money event elsewhere ends up here as a balanced journal entry."""

import calendar
import datetime as dt
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import Account, CostCenter, FiscalPeriod, JournalEntry, JournalLine, Voucher

ZERO = Decimal("0")
CENT = Decimal("0.01")

METHOD_ACCOUNT = {"cash": "CASH", "card": "CARD", "transfer": "BANK", "wallet": "WALLET", "cheque": "BANK"}
REVENUE_BY_CATEGORY = {
    "consultation": "REV_CONSULTATION",
    "procedure": "REV_PROCEDURE",
    "lab": "REV_LAB",
    "radiology": "REV_RADIOLOGY",
    "pharmacy": "REV_PHARMACY",
    "other": "REV_OTHER",
}


def account(key):
    acc = Account.objects.filter(system_key=key, is_active=True).first()
    if acc is None:
        raise ValidationError(_("No account is set for %(key)s in the chart of accounts.") % {"key": key})
    return acc


def branch_cost_center(branch):
    if branch is None:
        return None
    return CostCenter.objects.filter(branch=branch, clinic__isnull=True, is_active=True).first()


def check_period_open(day):
    period = FiscalPeriod.for_date(day)
    if period.status != "open":
        raise ValidationError(_("The period %(p)s is closed.") % {"p": period})
    return period


def _clean_lines(lines):
    """Lines are dicts: account (Account or system key), debit, credit, cost_center, description."""
    out = []
    for ln in lines:
        debit = Decimal(ln.get("debit") or 0).quantize(CENT)
        credit = Decimal(ln.get("credit") or 0).quantize(CENT)
        # A negative amount moves to the other side, so callers can pass signed values.
        if debit < 0:
            debit, credit = ZERO, credit - debit
        if credit < 0:
            debit, credit = debit - credit, ZERO
        if debit == 0 and credit == 0:
            continue
        acc = ln["account"]
        acc = account(acc) if isinstance(acc, str) else acc
        if not acc.is_postable or not acc.is_active:
            raise ValidationError(_("%(acc)s does not accept entries.") % {"acc": acc})
        out.append({**ln, "account": acc, "debit": debit, "credit": credit})
    return out


@transaction.atomic
def post_entry(
    *, branch, description, lines, date=None, source=None, reference="", user=None, kind="auto", cost_center="branch"
):
    """Create and post a balanced entry. ``source`` ("app.model", pk) makes automatic entries idempotent."""
    date = date or timezone.localdate()
    source_type, source_id = source or ("", None)
    if source_id is not None:
        existing = JournalEntry.objects.filter(
            source_type=source_type, source_id=source_id, reversal_of__isnull=True, status="posted"
        ).first()
        if existing:
            return existing
    check_period_open(date)
    lines = _clean_lines(lines)
    debit = sum((ln["debit"] for ln in lines), ZERO)
    credit = sum((ln["credit"] for ln in lines), ZERO)
    if not lines or debit != credit:
        raise ValidationError(_("The entry is not balanced (debit %(d)s, credit %(c)s).") % {"d": debit, "c": credit})
    default_cc = branch_cost_center(branch) if cost_center == "branch" else cost_center
    entry = JournalEntry.objects.create(
        branch=branch,
        date=date,
        description=description[:255],
        kind=kind,
        source_type=source_type,
        source_id=source_id,
        reference=reference[:60],
        status="posted",
        posted_at=timezone.now(),
        posted_by=user,
        total=debit,
        created_by=user,
    )
    JournalLine.objects.bulk_create(
        [
            JournalLine(
                entry=entry,
                account=ln["account"],
                debit=ln["debit"],
                credit=ln["credit"],
                cost_center=ln.get("cost_center", default_cc),
                description=(ln.get("description") or "")[:255],
            )
            for ln in lines
        ]
    )
    return entry


@transaction.atomic
def post_draft(entry, user):
    """Post a manual entry entered through the screen."""
    if JournalEntry.objects.select_for_update().get(pk=entry.pk).status != "draft":
        raise ValidationError(_("This entry is already posted."))
    if not user.has_perm("finance.approve_journalentry"):
        raise PermissionDenied
    check_period_open(entry.date)
    lines = list(entry.lines.select_related("account"))
    debit = sum((ln.debit for ln in lines), ZERO)
    credit = sum((ln.credit for ln in lines), ZERO)
    if len(lines) < 2 or debit != credit or debit == 0:
        raise ValidationError(_("The entry is not balanced (debit %(d)s, credit %(c)s).") % {"d": debit, "c": credit})
    for ln in lines:
        if not ln.account.is_postable:
            raise ValidationError(_("%(acc)s does not accept entries.") % {"acc": ln.account})
        if ln.debit and ln.credit:
            raise ValidationError(_("A line has both a debit and a credit."))
    entry.status, entry.posted_at, entry.posted_by, entry.total = "posted", timezone.now(), user, debit
    entry.save(update_fields=["status", "posted_at", "posted_by", "total", "updated_at"])
    return entry


@transaction.atomic
def reverse_entry(entry, user, date=None, reason=""):
    if JournalEntry.objects.select_for_update().get(pk=entry.pk).status != "posted":
        raise ValidationError(_("Only posted entries can be reversed."))
    date = date or timezone.localdate()
    check_period_open(date)
    rev = JournalEntry.objects.create(
        branch=entry.branch,
        date=date,
        kind=entry.kind,
        status="posted",
        posted_at=timezone.now(),
        posted_by=user,
        description=(_("Reversal of %(n)s") % {"n": entry.number} + (f" — {reason}" if reason else ""))[:255],
        reversal_of=entry,
        reference=entry.number,
        total=entry.total,
        created_by=user,
    )
    JournalLine.objects.bulk_create(
        [
            JournalLine(
                entry=rev,
                account=ln.account,
                cost_center=ln.cost_center,
                description=ln.description,
                debit=ln.credit,
                credit=ln.debit,
            )
            for ln in entry.lines.all()
        ]
    )
    entry.status = "reversed"
    entry.save(update_fields=["status", "updated_at"])
    return rev


def reverse_source(source_type, source_id, user=None, reason=""):
    entry = JournalEntry.objects.filter(
        source_type=source_type, source_id=source_id, status="posted", reversal_of__isnull=True
    ).first()
    return reverse_entry(entry, user, reason=reason) if entry else None


@transaction.atomic
def post_voucher(voucher, user):
    if Voucher.objects.select_for_update().get(pk=voucher.pk).status != "draft":
        raise ValidationError(_("This voucher is already posted."))
    if not user.has_perm("finance.approve_voucher"):
        raise PermissionDenied
    if voucher.amount <= 0:
        raise ValidationError(_("Enter an amount."))
    cash = {"account": voucher.cash_account, "description": voucher.party}
    other = {"account": voucher.counter_account, "description": voucher.description, "cost_center": voucher.cost_center}
    if voucher.kind == "receipt":
        cash["debit"], other["credit"] = voucher.amount, voucher.amount
    else:
        cash["credit"], other["debit"] = voucher.amount, voucher.amount
    if voucher.cost_center is None:
        other.pop("cost_center")
    entry = post_entry(
        branch=voucher.branch,
        date=voucher.date,
        description=voucher.description,
        lines=[other, cash],
        source=("finance.voucher", voucher.pk),
        reference=voucher.number,
        user=user,
        kind="voucher",
    )
    voucher.entry, voucher.status = entry, "posted"
    voucher.save(update_fields=["entry", "status", "updated_at"])
    return voucher


def close_period(period, user):
    if not user.has_perm("finance.approve_fiscalperiod"):
        raise PermissionDenied
    if period.status == "closed":
        raise ValidationError(_("This period is already closed."))
    drafts = JournalEntry.objects.filter(status="draft", date__year=period.year, date__month=period.month).count()
    drafts += Voucher.objects.filter(status="draft", date__year=period.year, date__month=period.month).count()
    if drafts:
        raise ValidationError(_("Post or delete the %(n)s draft entries in this period first.") % {"n": drafts})
    later_open = FiscalPeriod.objects.filter(status="open").filter(year__lt=period.year).exists() or (
        FiscalPeriod.objects.filter(status="open", year=period.year, month__lt=period.month).exists()
    )
    if later_open:
        raise ValidationError(_("Close the earlier periods first."))
    period.status, period.closed_at, period.closed_by = "closed", timezone.now(), user
    period.save()
    return period


def reopen_period(period, user):
    if not user.has_perm("finance.approve_fiscalperiod"):
        raise PermissionDenied
    if (
        FiscalPeriod.objects.filter(status="closed").filter(year__gt=period.year).exists()
        or FiscalPeriod.objects.filter(status="closed", year=period.year, month__gt=period.month).exists()
    ):
        raise ValidationError(_("Reopen the later periods first."))
    period.status, period.closed_at, period.closed_by = "open", None, None
    period.save()
    return period


# ---------------------------------------------------------------- posting rules for other modules


def invoice_lines(inv):
    revenue = defaultdict(lambda: ZERO)
    for line in inv.lines.exclude(status="cancelled"):
        revenue[REVENUE_BY_CATEGORY.get(line.category, "REV_OTHER")] += line.gross
    lines = [
        {"account": "AR_PATIENTS", "debit": inv.patient_share},
        {"account": "AR_INSURANCE", "debit": inv.insurer_share},
        {"account": "DISCOUNTS", "debit": inv.discount},
        {"account": "VAT_OUTPUT", "credit": inv.vat_amount},
    ]
    lines += [{"account": key, "credit": amount} for key, amount in revenue.items()]
    return lines


def post_invoice(inv):
    return post_entry(
        branch=inv.branch,
        date=timezone.localdate(inv.issued_at),
        lines=invoice_lines(inv),
        description=_("Invoice %(n)s · %(c)s") % {"n": inv.number, "c": inv.customer},
        source=("billing.invoice", inv.pk),
        reference=inv.number,
    )


def post_payment(p):
    return post_entry(
        branch=p.branch,
        date=timezone.localdate(p.created_at),
        description=_("Payment %(n)s for %(inv)s") % {"n": p.number, "inv": p.invoice.number},
        lines=[
            {"account": METHOD_ACCOUNT.get(p.method, "CASH"), "debit": p.amount},
            {"account": "AR_PATIENTS", "credit": p.amount},
        ],
        source=("billing.payment", p.pk),
        reference=p.number,
    )


def post_refund(r):
    inv = r.invoice
    vat = (r.amount * inv.vat_amount / inv.total).quantize(CENT) if inv.total else ZERO
    return post_entry(
        branch=r.branch,
        date=timezone.localdate(r.paid_at),
        description=_("Refund %(n)s on %(inv)s") % {"n": r.number, "inv": inv.number},
        lines=[
            {"account": "SALES_RETURNS", "debit": r.amount - vat},
            {"account": "VAT_OUTPUT", "debit": vat},
            {"account": METHOD_ACCOUNT.get(r.method, "CASH"), "credit": r.amount},
        ],
        source=("billing.refund", r.pk),
        reference=r.number,
    )


def post_shift_difference(shift):
    if not shift.difference:
        return None
    return post_entry(
        branch=shift.branch,
        date=timezone.localdate(shift.closed_at),
        description=_("Cash difference in shift %(n)s") % {"n": shift.number},
        lines=[
            {"account": "CASH", "debit": shift.difference},
            {"account": "CASH_OVER_SHORT", "credit": shift.difference},
        ],
        source=("billing.cashiershift", shift.pk),
        reference=shift.number,
    )


def post_claim_response(claim):
    reverse_source("billing.claim", claim.pk, reason=_("Updated insurer response"))
    rejected = claim.claimed_amount - claim.approved_amount
    if rejected <= 0:
        return None
    return post_entry(
        branch=claim.branch,
        description=_("Rejected items in claim %(n)s") % {"n": claim.number},
        lines=[{"account": "CLAIM_REJECTIONS", "debit": rejected}, {"account": "AR_INSURANCE", "credit": rejected}],
        source=("billing.claim", claim.pk),
        reference=claim.number,
    )


def post_claim_payment(claim, amount):
    return post_entry(
        branch=claim.branch,
        description=_("Insurer payment for claim %(n)s") % {"n": claim.number},
        lines=[{"account": "BANK", "debit": amount}, {"account": "AR_INSURANCE", "credit": amount}],
        reference=claim.payment_reference or claim.number,
    )


def _moves_cost(reference, kinds):
    from apps.inventory.models import StockMove

    total = ZERO
    for m in StockMove.objects.filter(reference=reference, kind__in=kinds):
        total += m.quantity * m.unit_cost
    return total.quantize(CENT)


def post_goods_received(grn):
    value = _moves_cost(grn.number, ["receipt"])
    if not value:
        return None
    return post_entry(
        branch=grn.branch,
        description=_("Goods received %(n)s") % {"n": grn.number},
        lines=[{"account": "INVENTORY", "debit": value}, {"account": "GRNI", "credit": value}],
        source=("inventory.goodsreceipt", grn.pk),
        reference=grn.number,
    )


def post_supplier_invoice(inv):
    return post_entry(
        branch=inv.branch,
        date=inv.invoice_date or timezone.localdate(),
        description=_("Supplier invoice %(n)s · %(s)s") % {"n": inv.number, "s": inv.supplier},
        lines=[
            {"account": "GRNI", "debit": inv.subtotal},
            {"account": "VAT_INPUT", "debit": inv.vat_amount},
            {"account": "AP", "credit": inv.total},
        ],
        source=("inventory.supplierinvoice", inv.pk),
        reference=inv.supplier_invoice_no or inv.number,
    )


def post_supplier_payment(p):
    return post_entry(
        branch=p.branch,
        date=p.payment_date or timezone.localdate(),
        description=_("Payment to %(s)s") % {"s": p.supplier},
        lines=[
            {"account": "AP", "debit": p.amount},
            {"account": METHOD_ACCOUNT.get(p.method, "BANK"), "credit": p.amount},
        ],
        source=("inventory.supplierpayment", p.pk),
        reference=p.number,
    )


def post_stock_adjustment(count):
    value = _moves_cost(count.number, ["adjustment"])
    if not value:
        return None
    return post_entry(
        branch=count.branch,
        description=_("Stock count %(n)s") % {"n": count.number},
        lines=[{"account": "INVENTORY", "debit": value}, {"account": "INVENTORY_ADJ", "credit": value}],
        source=("inventory.stockcount", count.pk),
        reference=count.number,
    )


def post_dispense_cost(dispense):
    cost = -_moves_cost(dispense.number, ["dispense", "issue"])
    if not cost:
        return None
    return post_entry(
        branch=dispense.branch,
        description=_("Cost of %(n)s") % {"n": dispense.number},
        lines=[{"account": "COGS", "debit": cost}, {"account": "INVENTORY", "credit": cost}],
        source=("pharmacy.dispense", dispense.pk),
        reference=dispense.number,
    )


def post_return_cost(ret):
    value = _moves_cost(ret.number, ["return"])
    if not value:
        return None
    return post_entry(
        branch=ret.branch,
        description=_("Stock back from %(n)s") % {"n": ret.number},
        lines=[{"account": "INVENTORY", "debit": value}, {"account": "COGS", "credit": value}],
        source=("pharmacy.pharmacyreturn", ret.pk),
        reference=ret.number,
    )


def post_payroll(run, user=None):
    """Accrue the month: salary and commission expense, employer GOSI; net pay and GOSI become payables."""
    t = run.slips.aggregate(
        earnings=Sum("basic") + Sum("housing") + Sum("transport") + Sum("other_allowance"),
        overtime=Sum("overtime_amount"),
        bonus=Sum("bonus"),
        absence=Sum("absence_deduction"),
        other=Sum("other_deduction"),
        commission=Sum("commission"),
        gosi_emp=Sum("gosi_employee"),
        gosi_er=Sum("gosi_employer"),
        net=Sum("net"),
    )
    t = {k: v or ZERO for k, v in t.items()}
    salaries = t["earnings"] + t["overtime"] + t["bonus"] - t["absence"] - t["other"]
    month_end = dt.date(run.year, run.month, calendar.monthrange(run.year, run.month)[1])
    return post_entry(
        branch=run.branch,
        date=month_end,
        description=_("Payroll %(p)s") % {"p": run.period},
        lines=[
            {"account": "SALARIES", "debit": salaries},
            {"account": "COMMISSIONS", "debit": t["commission"]},
            {"account": "GOSI_EXPENSE", "debit": t["gosi_er"]},
            {"account": "GOSI_PAYABLE", "credit": t["gosi_emp"] + t["gosi_er"]},
            {"account": "SALARIES_PAYABLE", "credit": t["net"]},
        ],
        source=("hr.payrollrun", run.pk),
        reference=run.number,
        user=user,
    )


def post_payroll_payment(run, user=None, account_key="BANK"):
    return post_entry(
        branch=run.branch,
        description=_("Salaries paid %(p)s") % {"p": run.period},
        lines=[
            {"account": "SALARIES_PAYABLE", "debit": run.net},
            {"account": account_key, "credit": run.net},
        ],
        source=("hr.payrollrun.payment", run.pk),
        reference=run.payment_reference or run.number,
        user=user,
    )
