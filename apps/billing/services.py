"""Billing rules: pricing, insurance split, invoices, payments, refunds, cashier shifts and claims."""

import base64
from datetime import UTC, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.models import ClinicSettings

from . import signals
from .models import (
    CashierShift,
    ChargeItem,
    Claim,
    ClaimLine,
    Invoice,
    PatientInsurance,
    Payment,
    PreAuthorization,
    Refund,
    ServicePriceItem,
)

ZERO = Decimal("0")
CENT = Decimal("0.01")
OPEN_STATUSES = ("issued", "partially_paid", "paid")


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- pricing


def primary_policy(patient, day=None):
    if patient is None:
        return None
    for policy in PatientInsurance.objects.filter(patient=patient).select_related("plan__company"):
        if policy.is_valid_on(day):
            return policy
    return None


def price_for(category, code, default, policy=None):
    """Insurer's price list first, then the default list, then the module's own price."""
    lists = []
    if policy is not None and policy.plan.company.price_list_id:
        lists.append(policy.plan.company.price_list_id)
    entries = {
        e.price_list_id: e.price
        for e in ServicePriceItem.objects.filter(kind=category, code=code, price_list__is_active=True).filter(
            Q(price_list_id__in=lists) | Q(price_list__is_default=True)
        )
    }
    for list_id in lists:
        if list_id in entries:
            return entries[list_id]
    defaults = [p for lid, p in entries.items() if lid not in lists]
    return defaults[0] if defaults else Decimal(default)


def vat_rate_for(patient, category, vat_applicable):
    if not vat_applicable:
        return ZERO
    nationality = (getattr(patient, "nationality", "") or "").strip().lower()
    exempt = {n.strip().lower() for n in settings.BILLING_VAT_EXEMPT_NATIONALITIES}
    if nationality and nationality in exempt and category in settings.BILLING_VAT_EXEMPT_CATEGORIES:
        return ZERO
    return ClinicSettings.load().vat_rate


# ---------------------------------------------------------------- charges and drafts


def open_draft_invoice(patient, branch, visit=None, user=None):
    """The patient's draft invoice for this visit (or for today without a visit), created on demand."""
    qs = Invoice.objects.filter(branch=branch, patient=patient, status="draft")
    if visit is not None:
        inv = (
            qs.filter(visit=visit).first()
            or qs.filter(visit__isnull=True, created_at__date=timezone.localdate()).first()
        )
    else:
        inv = qs.filter(created_at__date=timezone.localdate()).order_by("-pk").first()
    if inv is None:
        policy = primary_policy(patient)
        inv = Invoice.objects.create(
            branch=branch,
            patient=patient,
            visit=visit,
            policy=policy,
            kind="insurance" if policy else "cash",
            created_by=user,
        )
    elif visit is not None and inv.visit_id is None:
        inv.visit = visit
        inv.save(update_fields=["visit", "updated_at"])
    return inv


def raise_charge(
    *,
    branch,
    patient,
    category,
    code,
    description,
    price,
    quantity=1,
    visit=None,
    doctor=None,
    source=None,
    vat_applicable=True,
    invoice=None,
    auto_invoice=True,
    user=None,
):
    """Record a billable event; ``source`` is ("app.model", pk) and makes the call idempotent."""
    source_type, source_id = source or ("", None)
    if source_id is not None:
        existing = ChargeItem.objects.filter(source_type=source_type, source_id=source_id).first()
        if existing:
            return existing
    charge = ChargeItem(
        branch=branch,
        patient=patient,
        visit=visit,
        doctor=doctor,
        category=category,
        code=code,
        description=description[:200],
        source_type=source_type,
        source_id=source_id,
        quantity=Decimal(str(quantity)),
        list_price=money(price),
        unit_price=money(price),
        vat_applicable=vat_applicable,
        created_by=user,
    )
    if invoice is None and auto_invoice and patient is not None:
        invoice = open_draft_invoice(patient, branch, visit, user)
    if invoice is not None:
        if not invoice.is_editable:
            raise ValidationError(_("This invoice is already issued."))
        charge.invoice = invoice
        charge.status = "billed"
    charge.save()
    if invoice is not None:
        recalc_invoice(invoice)
    return charge


def attach_pending(invoice):
    """Pull the patient's charges that are not on any invoice yet."""
    n = ChargeItem.objects.filter(branch=invoice.branch, patient=invoice.patient, status="pending").update(
        invoice=invoice, status="billed"
    )
    if n:
        recalc_invoice(invoice)
    return n


def remove_line(line, user):
    inv = line.invoice
    if inv is None or not inv.is_editable:
        raise ValidationError(_("Only draft invoices can be changed."))
    # Clinical charges stay owed until their order is cancelled; hand-entered lines simply go away.
    line.status = "pending" if line.source_type else "cancelled"
    line.invoice = None
    line.save(update_fields=["status", "invoice", "updated_at"])
    recalc_invoice(inv)


def cancel_charges_for(source_type, ids):
    """Called when an order is cancelled. Returns issued invoices that still carry the cancelled service."""
    touched, issued = set(), set()
    for charge in ChargeItem.objects.filter(source_type=source_type, source_id__in=list(ids)).select_related("invoice"):
        if charge.status == "cancelled":
            continue
        if charge.invoice_id and not charge.invoice.is_editable:
            if charge.invoice.status != "cancelled":
                issued.add(charge.invoice)
            continue
        if charge.invoice_id:
            touched.add(charge.invoice)
        charge.status, charge.invoice = "cancelled", None
        charge.save(update_fields=["status", "invoice", "updated_at"])
    for inv in touched:
        recalc_invoice(inv)
    return list(issued)


# ---------------------------------------------------------------- insurance split


def _scale_insurer(lines, limit):
    """Shrink the insurer part of every line by the same factor so the insurer total fits ``limit``."""
    total = sum(ln["ins_net"] + ln["ins_vat"] for ln in lines)
    if total <= limit or total == 0:
        return
    factor = max(limit, ZERO) / total
    for ln in lines:
        new = money(ln["ins_net"] * factor)
        ln["pat_net"] += ln["ins_net"] - new
        ln["ins_net"] = new
        _split_vat(ln)


def _split_vat(ln):
    ln["pat_vat"] = money(ln["pat_net"] * ln["rate"] / 100)
    ln["ins_vat"] = ln["vat"] - ln["pat_vat"]


def insurer_used_this_year(policy, exclude_invoice=None):
    year = timezone.localdate().year
    qs = Invoice.objects.filter(policy=policy, status__in=OPEN_STATUSES, issued_at__year=year)
    if exclude_invoice is not None:
        qs = qs.exclude(pk=exclude_invoice.pk)
    return qs.aggregate(s=Sum("insurer_share"))["s"] or ZERO


@transaction.atomic
def recalc_invoice(inv, reprice=True):
    if not inv.is_editable:
        return inv
    policy = inv.policy if inv.kind == "insurance" else None
    plan = policy.plan if policy else None
    charges = list(inv.lines.exclude(status="cancelled"))
    rows = []
    for c in charges:
        if reprice and c.category != "pharmacy":
            c.unit_price = money(price_for(c.category, c.code, c.list_price, policy))
        c.discount = min(c.discount, c.gross)
        net = c.gross - c.discount
        rate = vat_rate_for(inv.patient, c.category, c.vat_applicable)
        vat = money(net * rate / 100)
        covered = plan is not None and plan.covers(c.category)
        pat_net = money(net * plan.coinsurance_percent / 100) if covered else net
        row = {"c": c, "rate": rate, "vat": vat, "pat_net": pat_net, "ins_net": net - pat_net, "covered": covered}
        _split_vat(row)
        rows.append(row)
    if plan is not None:
        covered = [r for r in rows if r["covered"]]
        cap = plan.max_patient_share
        pat_total = sum(r["pat_net"] + r["pat_vat"] for r in covered)
        if cap > 0 and pat_total > cap:
            # The cap moves the excess to the insurer, spread by each line's share.
            factor = cap / pat_total
            for r in covered:
                new = money(r["pat_net"] * factor)
                r["ins_net"] += r["pat_net"] - new
                r["pat_net"] = new
                _split_vat(r)
        if plan.annual_limit > 0:
            _scale_insurer(covered, plan.annual_limit - insurer_used_this_year(policy, inv))
        if inv.preauth_id and inv.preauth.status in ("approved", "used"):
            _scale_insurer(covered, inv.preauth.approved_amount)
    totals = dict.fromkeys(["gross", "discount", "vat_amount", "patient_share", "insurer_share"], ZERO)
    for r in rows:
        c = r["c"]
        c.vat_rate, c.vat_amount = r["rate"], r["vat"]
        c.patient_amount = r["pat_net"] + r["pat_vat"]
        c.insurer_amount = r["ins_net"] + r["ins_vat"]
        c.save(
            update_fields=[
                "unit_price",
                "discount",
                "vat_rate",
                "vat_amount",
                "patient_amount",
                "insurer_amount",
                "updated_at",
            ]
        )
        totals["gross"] += c.gross
        totals["discount"] += c.discount
        totals["vat_amount"] += c.vat_amount
        totals["patient_share"] += c.patient_amount
        totals["insurer_share"] += c.insurer_amount
    for k, v in totals.items():
        setattr(inv, k, v)
    inv.net = inv.gross - inv.discount
    inv.total = inv.net + inv.vat_amount
    inv.save(update_fields=[*totals, "net", "total", "updated_at"])
    return inv


def set_payer(inv, user, policy=None):
    """Switch a draft between cash and one of the patient's valid policies; prices follow the payer."""
    if not inv.is_editable:
        raise ValidationError(_("Only draft invoices can be changed."))
    if policy is not None:
        if policy.patient_id != inv.patient_id or not policy.is_valid_on():
            raise ValidationError(_("This insurance is not valid for the patient today."))
        inv.kind, inv.policy = "insurance", policy
    else:
        inv.kind, inv.policy, inv.preauth = "cash", None, None
    inv.save(update_fields=["kind", "policy", "preauth", "updated_at"])
    return recalc_invoice(inv)


def apply_discount(inv, user, amount, reason=""):
    """Invoice-level discount spread over the lines. Above the limit it needs the approve permission."""
    if not inv.is_editable:
        raise ValidationError(_("Only draft invoices can be changed."))
    amount = money(amount)
    if amount < 0 or amount > inv.gross:
        raise ValidationError(_("The discount must be between 0 and the invoice amount."))
    if not (user.has_perm("billing.change_invoice") or user.has_perm("billing.approve_invoice")):
        raise PermissionDenied
    percent = amount * 100 / inv.gross if inv.gross else ZERO
    if percent > settings.BILLING_DISCOUNT_LIMIT_PERCENT and not user.has_perm("billing.approve_invoice"):
        raise ValidationError(
            _("Discounts above %(limit)s%% need a manager's approval.")
            % {"limit": settings.BILLING_DISCOUNT_LIMIT_PERCENT}
        )
    if amount and not reason.strip():
        raise ValidationError(_("Enter the reason for the discount."))
    lines = list(inv.lines.exclude(status="cancelled"))
    left = amount
    for i, line in enumerate(sorted(lines, key=lambda x: x.gross)):
        share = left if i == len(lines) - 1 else money(amount * line.gross / inv.gross) if inv.gross else ZERO
        line.discount = min(share, line.gross)
        left -= line.discount
        line.save(update_fields=["discount", "updated_at"])
    inv.discount_reason = reason.strip()
    inv.discount_approved_by = user if amount else None
    inv.save(update_fields=["discount_reason", "discount_approved_by", "updated_at"])
    return recalc_invoice(inv)


def _set_paid_status(inv):
    if inv.balance <= 0:
        inv.status = "paid"
    elif inv.paid_amount > 0:
        inv.status = "partially_paid"
    else:
        inv.status = "issued"


@transaction.atomic
def issue_invoice(inv, user):
    if Invoice.objects.select_for_update().get(pk=inv.pk).status != "draft":
        raise ValidationError(_("This invoice is already issued."))
    recalc_invoice(inv)
    if not inv.lines.exclude(status="cancelled").exists():
        raise ValidationError(_("Add at least one service before issuing."))
    if inv.kind == "insurance":
        if inv.policy is None or not inv.policy.is_valid_on():
            raise ValidationError(_("The patient's insurance is not valid today."))
        threshold = inv.policy.plan.preauth_above
        if threshold > 0 and inv.insurer_share > threshold and not (inv.preauth_id and inv.preauth.usable()):
            raise ValidationError(
                _("The insurer share is above %(limit)s; attach an approved pre-authorization.") % {"limit": threshold}
            )
    inv.issued_at = timezone.now()
    _set_paid_status(inv)
    inv.save(update_fields=["issued_at", "status", "updated_at"])
    if inv.preauth_id:
        PreAuthorization.objects.filter(pk=inv.preauth_id).update(status="used")
    transaction.on_commit(lambda: signals.invoice_issued.send(Invoice, invoice=inv))
    return inv


@transaction.atomic
def cancel_invoice(inv, user, reason):
    locked = Invoice.objects.select_for_update().get(pk=inv.pk)
    if locked.status == "cancelled":
        raise ValidationError(_("This invoice is already cancelled."))
    was_issued = locked.status != "draft"
    if was_issued and not user.has_perm("billing.approve_invoice"):
        raise PermissionDenied
    if not reason.strip():
        raise ValidationError(_("Enter the reason for cancelling."))
    if locked.paid_amount - locked.refunded_amount > 0:
        raise ValidationError(_("Refund the payments before cancelling."))
    if hasattr(locked, "claim_line"):
        raise ValidationError(_("This invoice is in an insurance claim."))
    # Charges go back to "not invoiced" so a corrected invoice can pick them up.
    inv.lines.exclude(status="cancelled").update(invoice=None, status="pending")
    inv.status, inv.cancel_reason = "cancelled", reason.strip()
    inv.save(update_fields=["status", "cancel_reason", "updated_at"])
    if was_issued:
        transaction.on_commit(lambda: signals.invoice_cancelled.send(Invoice, invoice=inv))
    return inv


# ---------------------------------------------------------------- cashier


def current_shift(user):
    return CashierShift.objects.filter(cashier=user, status="open").first()


def open_shift(user, branch, opening_float=ZERO):
    if current_shift(user):
        raise ValidationError(_("You already have an open shift."))
    return CashierShift.objects.create(
        branch=branch, cashier=user, opening_float=money(opening_float or 0), created_by=user
    )


def shift_summary(shift):
    pays = shift.payments.values("method").annotate(total=Sum("amount"))
    by_method = {p["method"]: p["total"] for p in pays}
    refunds = shift.refunds.filter(status="paid").values("method").annotate(total=Sum("amount"))
    out = {r["method"]: r["total"] for r in refunds}
    expected = shift.opening_float + by_method.get("cash", ZERO) - out.get("cash", ZERO)
    return {
        "by_method": by_method,
        "refunds": out,
        "expected_cash": expected,
        "collected": sum(by_method.values(), ZERO),
        "refunded": sum(out.values(), ZERO),
    }


@transaction.atomic
def close_shift(shift, user, counted_cash, notes=""):
    if CashierShift.objects.select_for_update().get(pk=shift.pk).status != "open":
        raise ValidationError(_("This shift is already closed."))
    if shift.cashier_id != user.pk and not user.has_perm("billing.approve_cashiershift"):
        raise PermissionDenied
    summary = shift_summary(shift)
    shift.expected_cash = summary["expected_cash"]
    shift.counted_cash = money(counted_cash)
    shift.difference = shift.counted_cash - shift.expected_cash
    shift.closed_at, shift.status, shift.notes = timezone.now(), "closed", notes
    shift.save()
    transaction.on_commit(lambda: signals.shift_closed.send(CashierShift, shift=shift))
    return shift


@transaction.atomic
def record_payments(inv, user, rows, require_shift=True):
    """Split payment: ``rows`` are dicts with method, amount and an optional reference."""
    locked = Invoice.objects.select_for_update().get(pk=inv.pk)
    if locked.status == "draft":
        issue_invoice(inv, user)
        locked = Invoice.objects.get(pk=inv.pk)
    if locked.status not in ("issued", "partially_paid"):
        raise ValidationError(_("Nothing is due on this invoice."))
    rows = [r for r in rows if Decimal(str(r.get("amount") or 0)) > 0]
    if not rows:
        raise ValidationError(_("Enter an amount."))
    total = sum(money(r["amount"]) for r in rows)
    if total > locked.balance:
        raise ValidationError(_("The amount is more than the balance of %(due)s.") % {"due": locked.balance})
    shift = current_shift(user)
    if require_shift and shift is None:
        raise ValidationError(_("Open a cashier shift first."))
    payments = []
    for r in rows:
        if r["method"] != "cash" and not (r.get("reference") or "").strip() and r["method"] in ("transfer",):
            raise ValidationError(_("Enter the transfer reference."))
        payments.append(
            Payment.objects.create(
                branch=inv.branch,
                invoice=inv,
                shift=shift,
                method=r["method"],
                amount=money(r["amount"]),
                reference=(r.get("reference") or "")[:60],
                created_by=user,
            )
        )
    inv.paid_amount = locked.paid_amount + total
    inv.status = locked.status
    inv.issued_at = locked.issued_at
    _set_paid_status(inv)
    inv.save(update_fields=["paid_amount", "status", "updated_at"])
    for p in payments:
        transaction.on_commit(lambda p=p: signals.payment_received.send(Payment, payment=p))
    return payments


def pending_refunds(inv):
    return inv.refunds.filter(status__in=("requested", "approved")).aggregate(s=Sum("amount"))["s"] or ZERO


def request_refund(inv, user, amount, reason, method="cash"):
    amount = money(amount)
    if amount <= 0:
        raise ValidationError(_("Enter an amount."))
    if not reason.strip():
        raise ValidationError(_("Enter the reason for the refund."))
    if amount > inv.refundable - pending_refunds(inv):
        raise ValidationError(_("The refund is more than what was paid."))
    return Refund.objects.create(
        branch=inv.branch, invoice=inv, amount=amount, reason=reason.strip(), method=method, created_by=user
    )


@transaction.atomic
def decide_refund(refund, user, approve=True):
    if Refund.objects.select_for_update().get(pk=refund.pk).status != "requested":
        raise ValidationError(_("This refund is already decided."))
    if not user.has_perm("billing.approve_refund"):
        raise PermissionDenied
    if approve and refund.created_by_id == user.pk and not user.is_superuser:
        raise ValidationError(_("Someone other than the requester must approve a refund."))
    refund.status = "approved" if approve else "rejected"
    refund.approved_by, refund.approved_at = user, timezone.now()
    refund.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
    return refund


@transaction.atomic
def pay_refund(refund, user):
    if Refund.objects.select_for_update().get(pk=refund.pk).status != "approved":
        raise ValidationError(_("Approve the refund first."))
    inv = Invoice.objects.select_for_update().get(pk=refund.invoice_id)
    if refund.amount > inv.refundable:
        raise ValidationError(_("The refund is more than what was paid."))
    shift = current_shift(user)
    if refund.method == "cash" and shift is None:
        raise ValidationError(_("Open a cashier shift first."))
    refund.status, refund.paid_at, refund.shift = "paid", timezone.now(), shift
    refund.save(update_fields=["status", "paid_at", "shift", "updated_at"])
    inv.refunded_amount += refund.amount
    # The refund also credits the patient's share, so the balance stays settled.
    inv.patient_share -= refund.amount
    inv.save(update_fields=["refunded_amount", "patient_share", "updated_at"])
    refund.invoice = inv
    transaction.on_commit(lambda: signals.refund_paid.send(Refund, refund=refund))
    return refund


# ---------------------------------------------------------------- pre-authorizations and claims


def decide_preauth(pa, user, approved_amount, approval_no="", valid_until=None, notes=""):
    if pa.status != "requested":
        raise ValidationError(_("This request is already decided."))
    approved_amount = money(approved_amount or 0)
    pa.approved_amount = approved_amount
    pa.status = "approved" if approved_amount > 0 else "rejected"
    if pa.status == "approved" and not approval_no.strip():
        raise ValidationError(_("Enter the insurer's approval number."))
    pa.approval_no, pa.valid_until, pa.notes = approval_no.strip(), valid_until, notes or pa.notes
    pa.decided_at = timezone.now()
    pa.save()
    return pa


def claimable_invoices(company, branch, date_from, date_to):
    return (
        Invoice.objects.filter(
            branch=branch,
            kind="insurance",
            policy__plan__company=company,
            status__in=OPEN_STATUSES,
            insurer_share__gt=0,
            issued_at__date__gte=date_from,
            issued_at__date__lte=date_to,
            claim_line__isnull=True,
        )
        .select_related("patient", "policy")
        .order_by("issued_at")
    )


@transaction.atomic
def build_claim(company, branch, date_from, date_to, user):
    invoices = list(claimable_invoices(company, branch, date_from, date_to))
    if not invoices:
        raise ValidationError(_("No unclaimed insurance invoices in this period."))
    claim = Claim.objects.create(
        branch=branch, company=company, period_from=date_from, period_to=date_to, created_by=user
    )
    ClaimLine.objects.bulk_create(
        [ClaimLine(claim=claim, invoice=inv, claimed_amount=inv.insurer_share) for inv in invoices]
    )
    claim.claimed_amount = sum((inv.insurer_share for inv in invoices), ZERO)
    claim.save(update_fields=["claimed_amount", "updated_at"])
    return claim


def submit_claim(claim, user):
    if claim.status != "draft":
        raise ValidationError(_("This claim is already submitted."))
    claim.status, claim.submitted_at = "submitted", timezone.now()
    claim.save(update_fields=["status", "submitted_at", "updated_at"])
    transaction.on_commit(lambda: signals.claim_submitted.send(Claim, claim=claim))
    return claim


@transaction.atomic
def record_claim_response(claim, user, decisions):
    """``decisions``: {line_id: (approved_amount, reason)}; lines left out are approved in full."""
    if claim.status not in ("submitted", "responded"):
        raise ValidationError(_("Submit the claim first."))
    if not user.has_perm("billing.approve_claim"):
        raise PermissionDenied
    approved_total = ZERO
    for line in claim.lines.all():
        amount, reason = decisions.get(line.pk, (line.claimed_amount, ""))
        amount = min(max(money(amount), ZERO), line.claimed_amount)
        if amount < line.claimed_amount and not (reason or "").strip():
            raise ValidationError(_("Enter the rejection reason for %(inv)s.") % {"inv": line.invoice.number})
        line.approved_amount, line.rejection_reason = amount, (reason or "").strip()
        line.status = "approved" if amount == line.claimed_amount else "rejected" if amount == 0 else "partial"
        line.save(update_fields=["approved_amount", "rejection_reason", "status"])
        approved_total += amount
    claim.approved_amount, claim.status = approved_total, "responded"
    claim.save(update_fields=["approved_amount", "status", "updated_at"])
    transaction.on_commit(lambda: signals.claim_responded.send(Claim, claim=claim))
    return claim


@transaction.atomic
def record_claim_payment(claim, user, amount, reference=""):
    if claim.status not in ("responded", "partially_paid"):
        raise ValidationError(_("Record the insurer's response first."))
    amount = money(amount)
    if amount <= 0 or claim.paid_amount + amount > claim.approved_amount:
        raise ValidationError(_("The payment is more than the approved amount."))
    claim.paid_amount += amount
    claim.payment_reference = reference or claim.payment_reference
    claim.status = "paid" if claim.paid_amount >= claim.approved_amount else "partially_paid"
    claim.save(update_fields=["paid_amount", "payment_reference", "status", "updated_at"])
    transaction.on_commit(lambda: signals.claim_paid.send(Claim, claim=claim, amount=amount))
    return claim


# ---------------------------------------------------------------- ZATCA


def zatca_tlv(inv):
    """Phase-1 simplified tax invoice QR: seller, VAT number, time, total and VAT as base64 TLV."""
    cs = ClinicSettings.load()
    stamp = (inv.issued_at or inv.created_at).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    fields = [cs.name_ar, cs.tax_number or "", stamp, f"{inv.total:.2f}", f"{inv.vat_amount:.2f}"]
    out = bytearray()
    for tag, value in enumerate(fields, start=1):
        raw = value.encode("utf-8")
        out += bytes([tag, len(raw)]) + raw
    return base64.b64encode(bytes(out)).decode()


def decode_tlv(data):
    raw, i, out = base64.b64decode(data), 0, {}
    while i < len(raw):
        tag, length = raw[i], raw[i + 1]
        out[tag] = raw[i + 2 : i + 2 + length].decode("utf-8")
        i += 2 + length
    return out


# ---------------------------------------------------------------- clinical hooks


def consultation_charge(visit):
    doctor = visit.doctor
    since = visit.started_at - timedelta(days=settings.BILLING_FOLLOW_UP_DAYS)
    follow_up = (
        doctor.follow_up_fee > 0
        and visit.patient.visits.filter(doctor=doctor, started_at__gte=since, started_at__lt=visit.started_at)
        .exclude(pk=visit.pk)
        .exists()
    )
    fee = doctor.follow_up_fee if follow_up else doctor.consultation_fee
    if fee <= 0:
        return None
    label = _("Follow-up visit") if follow_up else _("Consultation")
    return raise_charge(
        branch=visit.branch,
        patient=visit.patient,
        visit=visit,
        doctor=doctor,
        category="consultation",
        code="FOLLOWUP" if follow_up else "CONSULT",
        description=f"{label} · {doctor}",
        price=fee,
        source=("emr.visit", visit.pk),
    )
