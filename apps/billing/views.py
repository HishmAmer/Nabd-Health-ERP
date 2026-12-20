from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.branching import default_branch
from apps.core.crud import Action, Column, Crud, Inline, badge
from apps.core.exports import pdf_response, xlsx_response
from apps.core.models import ClinicSettings
from apps.core.qr import qr_data_uri
from apps.patients.models import Patient

from . import services
from .forms import (
    AddServiceForm,
    BuildClaimForm,
    CancelForm,
    ClaimPaymentForm,
    CloseShiftForm,
    DiscountForm,
    InsuranceCompanyForm,
    InsurancePlanForm,
    OpenShiftForm,
    PatientInsuranceForm,
    PreAuthDecisionForm,
    PreAuthForm,
    PriceEntryFormSet,
    PriceListForm,
    RefundRequestForm,
    ServiceItemForm,
)
from .models import (
    PAYMENT_METHODS,
    CashierShift,
    Claim,
    InsuranceCompany,
    InsurancePlan,
    Invoice,
    PatientInsurance,
    Payment,
    PreAuthorization,
    PriceList,
    Refund,
    ServiceItem,
)


class StatusCrud(Crud):
    def render_cell(self, obj, col):
        if col.field == "status":
            return badge(obj.status, obj.get_status_display())
        return super().render_cell(obj, col)


def _customer(obj):
    return obj.customer


# --- invoices ------------------------------------------------------------------------------------------------


class InvoiceCrud(StatusCrud):
    model = Invoice
    namespace = "billing"
    icon = "receipt"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("number", ltr=True, link=True),
        Column("patient", label=_l("Patient / customer"), accessor=_customer),
        Column("kind"),
        Column("status"),
        Column("total", num=True),
        Column("patient_share", num=True),
        Column("insurer_share", num=True),
        Column("balance", label=_l("Balance"), num=True, accessor=lambda o: o.balance, sortable=False),
        Column("created_at"),
    ]
    search_fields = ["number", "patient__mrn", "patient__name_ar", "patient__mobile", "customer_name"]
    filters = ["status", "kind"]
    date_filter = "created_at"
    select_related = ["patient"]
    ordering = ["-created_at"]
    detail_template = "billing/invoice_detail.html"
    list_template = "billing/invoice_list.html"

    def extra_detail_context(self, request, obj):
        policies = []
        if obj.patient_id and obj.is_editable:
            policies = [
                p
                for p in PatientInsurance.objects.filter(patient=obj.patient).select_related("plan__company")
                if p.is_valid_on()
            ]
        preauths = []
        if obj.is_editable and obj.policy_id:
            preauths = [p for p in PreAuthorization.objects.filter(policy=obj.policy, status="approved") if p.usable()]
        return {
            "lines": obj.lines.exclude(status="cancelled").select_related("doctor"),
            "payments": obj.payments.select_related("created_by"),
            "refunds": obj.refunds.all(),
            "policies": policies,
            "preauths": preauths,
            "service_form": AddServiceForm(request=request),
            "discount_form": DiscountForm(
                request=request, initial={"amount": obj.discount, "reason": obj.discount_reason}
            ),
            "refund_form": RefundRequestForm(request=request),
            "cancel_form": CancelForm(request=request),
            "discount_limit": settings.BILLING_DISCOUNT_LIMIT_PERCENT,
            "shift": services.current_shift(request.user),
        }


def _invoice(request, pk):
    return get_object_or_404(
        Invoice.objects.for_branch(request.branch).select_related("patient", "policy__plan"), pk=pk
    )


@login_required
@permission_required("billing.add_invoice", raise_exception=True)
def invoice_from_patient(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    inv = services.open_draft_invoice(patient, default_branch(request), user=request.user)
    services.attach_pending(inv)
    return redirect("billing:invoice_detail", inv.pk)


def _dec(value):
    try:
        return Decimal(str(value).strip() or "0")
    except InvalidOperation as exc:
        raise ValidationError(_("Enter a number.")) from exc


@login_required
@require_POST
def invoice_action(request, pk, name):
    inv = _invoice(request, pk)
    user = request.user
    try:
        if name == "issue" and user.has_perm("billing.change_invoice"):
            services.issue_invoice(inv, user)
            messages.success(request, _("Invoice issued."))
        elif name == "add" and user.has_perm("billing.change_invoice"):
            form = AddServiceForm(request.POST, request=request)
            if not form.is_valid():
                raise ValidationError(_("Choose a service and a quantity."))
            s = form.cleaned_data["service"]
            services.raise_charge(
                branch=inv.branch,
                patient=inv.patient,
                visit=inv.visit,
                doctor=inv.visit.doctor if inv.visit_id else None,
                category=s.category,
                code=s.code,
                description=s.name,
                price=s.price,
                quantity=form.cleaned_data["quantity"],
                vat_applicable=s.vat_applicable,
                invoice=inv,
                user=user,
            )
        elif name == "remove" and user.has_perm("billing.change_invoice"):
            line = get_object_or_404(inv.lines, pk=request.POST.get("line"))
            services.remove_line(line, user)
        elif name == "payer" and user.has_perm("billing.change_invoice"):
            policy = None
            if request.POST.get("policy"):
                policy = get_object_or_404(PatientInsurance, pk=request.POST["policy"], patient=inv.patient)
            services.set_payer(inv, user, policy)
        elif name == "preauth" and user.has_perm("billing.change_invoice"):
            pa = None
            if request.POST.get("preauth"):
                pa = get_object_or_404(PreAuthorization, pk=request.POST["preauth"], policy=inv.policy)
            inv.preauth = pa
            inv.save(update_fields=["preauth", "updated_at"])
            services.recalc_invoice(inv)
        elif name == "discount" and (
            user.has_perm("billing.change_invoice") or user.has_perm("billing.approve_invoice")
        ):
            services.apply_discount(inv, user, _dec(request.POST.get("amount")), request.POST.get("reason", ""))
            messages.success(request, _("Discount applied."))
        elif name == "cancel" and user.has_perm("billing.change_invoice"):
            services.cancel_invoice(inv, user, request.POST.get("reason", ""))
            messages.success(request, _("Invoice cancelled."))
        elif name == "refund" and user.has_perm("billing.add_refund"):
            form = RefundRequestForm(request.POST, request=request)
            if not form.is_valid():
                raise ValidationError(_("Enter the amount, method and reason."))
            d = form.cleaned_data
            r = services.request_refund(inv, user, d["amount"], d["reason"], d["method"])
            messages.success(request, _("Refund %(n)s sent for approval.") % {"n": r.number})
        else:
            raise PermissionDenied
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect("billing:invoice_detail", inv.pk)


@login_required
@permission_required("billing.add_payment", raise_exception=True)
def invoice_pay(request, pk):
    inv = _invoice(request, pk)
    if inv.status in ("paid", "cancelled"):
        messages.info(request, _("Nothing is due on this invoice."))
        return redirect("billing:invoice_detail", inv.pk)
    shift = services.current_shift(request.user)
    rows = []
    if request.method == "POST":
        methods = dict(PAYMENT_METHODS)
        for i in range(6):
            method = request.POST.get(f"method_{i}")
            amount = request.POST.get(f"amount_{i}", "").strip()
            if method in methods and amount:
                rows.append({"method": method, "amount": amount, "reference": request.POST.get(f"ref_{i}", "")})
        try:
            for r in rows:
                r["amount"] = _dec(r["amount"])
            payments = services.record_payments(inv, request.user, rows)
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            messages.success(request, _("Payment recorded."))
            if request.POST.get("print"):
                return redirect("billing:receipt_pdf", payments[0].pk)
            return redirect("billing:invoice_detail", inv.pk)
    if inv.is_editable:
        services.recalc_invoice(inv)
    return render(
        request,
        "billing/pay.html",
        {"inv": inv, "shift": shift, "methods": PAYMENT_METHODS, "lines": inv.lines.exclude(status="cancelled")},
    )


@login_required
@permission_required("billing.print_invoice", raise_exception=True)
def invoice_pdf(request, pk):
    return invoice_pdf_response(request, _invoice(request, pk))


def invoice_pdf_response(request, inv):
    """Shared with the patient portal."""
    ctx = {
        "inv": inv,
        "lines": inv.lines.exclude(status="cancelled"),
        "cs": ClinicSettings.load(),
        "qr": qr_data_uri(services.zatca_tlv(inv)) if inv.issued_at else None,
        "payments": inv.payments.all(),
    }
    return pdf_response(inv.number, "billing/pdf/invoice.html", ctx, request)


@login_required
@permission_required("billing.print_payment", raise_exception=True)
def receipt_pdf(request, pk):
    p = get_object_or_404(Payment.objects.for_branch(request.branch).select_related("invoice__patient"), pk=pk)
    return pdf_response(
        p.number, "billing/pdf/receipt.html", {"p": p, "inv": p.invoice, "cs": ClinicSettings.load()}, request
    )


# --- cashier -------------------------------------------------------------------------------------------------


@login_required
@permission_required("billing.view_payment", raise_exception=True)
def cashier(request):
    branch = request.branch
    shift = services.current_shift(request.user)
    q = request.GET.get("q", "").strip()
    due = (
        Invoice.objects.for_branch(branch)
        .filter(status__in=["draft", "issued", "partially_paid"])
        .filter(Q(total__gt=0) | Q(status="draft"))
        .select_related("patient")
        .order_by("-created_at")
    )
    if q:
        due = due.filter(
            Q(number__icontains=q)
            | Q(patient__mrn__iexact=q)
            | Q(patient__name_ar__icontains=q)
            | Q(patient__mobile__icontains=q)
            | Q(customer_name__icontains=q)
        )
    else:
        due = due.filter(created_at__gte=timezone.now() - timedelta(days=7))
    ctx = {
        "shift": shift,
        "due": due[:60],
        "q": q,
        "summary": services.shift_summary(shift) if shift else None,
        "open_form": OpenShiftForm(request=request),
        "close_form": CloseShiftForm(request=request),
        "approvals": Refund.objects.for_branch(branch).filter(status="approved").count(),
    }
    if request.headers.get("HX-Target") == "cashier-due":
        return render(request, "billing/_due.html", ctx)
    return render(request, "billing/cashier.html", ctx)


@login_required
@permission_required("billing.add_cashiershift", raise_exception=True)
@require_POST
def shift_open(request):
    form = OpenShiftForm(request.POST, request=request)
    if form.is_valid():
        try:
            services.open_shift(request.user, default_branch(request), form.cleaned_data["opening_float"])
            messages.success(request, _("Shift opened."))
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
    return redirect("billing:cashier")


@login_required
@require_POST
def shift_close(request, pk):
    shift = get_object_or_404(CashierShift.objects.for_branch(request.branch), pk=pk)
    form = CloseShiftForm(request.POST, request=request)
    if not form.is_valid():
        messages.error(request, _("Enter the counted cash."))
        return redirect("billing:cashier")
    try:
        services.close_shift(shift, request.user, form.cleaned_data["counted_cash"], form.cleaned_data["notes"])
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("billing:cashier")
    messages.success(request, _("Shift closed."))
    return redirect("billing:shift_detail", shift.pk)


class ShiftCrud(StatusCrud):
    model = CashierShift
    namespace = "billing"
    slug = "shift"
    icon = "wallet"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("number", ltr=True, link=True),
        Column("cashier"),
        Column("status"),
        Column("opened_at"),
        Column("closed_at"),
        Column("expected_cash", num=True),
        Column("counted_cash", num=True),
        Column("difference", num=True),
    ]
    filters = ["status", "cashier"]
    date_filter = "opened_at"
    select_related = ["cashier"]
    ordering = ["-opened_at"]
    detail_template = "billing/shift_detail.html"

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if not request.user.has_perm("billing.approve_cashiershift"):
            qs = qs.filter(cashier=request.user)
        return qs

    def extra_detail_context(self, request, obj):
        return {
            "summary": services.shift_summary(obj),
            "payments": obj.payments.select_related("invoice"),
            "refunds_paid": obj.refunds.filter(status="paid"),
            "methods": dict(PAYMENT_METHODS),
        }


class PaymentCrud(Crud):
    model = Payment
    namespace = "billing"
    icon = "banknote"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("number", ltr=True, link=True),
        Column("invoice", ltr=True),
        Column("method"),
        Column("amount", num=True),
        Column("reference"),
        Column("created_at"),
        Column("created_by"),
    ]
    search_fields = ["number", "invoice__number", "reference"]
    filters = ["method"]
    date_filter = "created_at"
    select_related = ["invoice", "created_by"]
    ordering = ["-created_at"]
    detail_actions = [Action(_l("Receipt"), "billing:receipt_pdf", "printer", perm="billing.print_payment")]


class RefundCrud(StatusCrud):
    model = Refund
    namespace = "billing"
    icon = "undo-2"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("number", ltr=True, link=True),
        Column("invoice", ltr=True),
        Column("amount", num=True),
        Column("method"),
        Column("reason"),
        Column("status"),
        Column("created_by"),
        Column("created_at"),
    ]
    search_fields = ["number", "invoice__number", "reason"]
    filters = ["status", "method"]
    date_filter = "created_at"
    select_related = ["invoice", "created_by"]
    ordering = ["-created_at"]
    detail_actions = [
        Action(
            _l("Approve"),
            "billing:refund_approve",
            "check",
            perm="billing.approve_refund",
            post=True,
            condition=lambda o: o.status == "requested",
        ),
        Action(
            _l("Reject"),
            "billing:refund_reject",
            "x",
            perm="billing.approve_refund",
            post=True,
            confirm=_l("Reject this refund?"),
            condition=lambda o: o.status == "requested",
        ),
        Action(
            _l("Pay out"),
            "billing:refund_pay",
            "banknote",
            perm="billing.add_refund",
            post=True,
            confirm=_l("Hand the money to the patient now?"),
            condition=lambda o: o.status == "approved",
        ),
    ]


def _refund_action(request, pk, fn, ok):
    refund = get_object_or_404(Refund.objects.for_branch(request.branch), pk=pk)
    try:
        fn(refund)
        messages.success(request, ok)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect("billing:refund_detail", refund.pk)


@login_required
@require_POST
def refund_approve(request, pk):
    return _refund_action(request, pk, lambda r: services.decide_refund(r, request.user, True), _("Refund approved."))


@login_required
@require_POST
def refund_reject(request, pk):
    return _refund_action(request, pk, lambda r: services.decide_refund(r, request.user, False), _("Refund rejected."))


@login_required
@permission_required("billing.add_refund", raise_exception=True)
@require_POST
def refund_pay(request, pk):
    return _refund_action(request, pk, lambda r: services.pay_refund(r, request.user), _("Refund paid out."))


# --- prices and insurance ------------------------------------------------------------------------------------


class ServiceItemCrud(Crud):
    model = ServiceItem
    namespace = "billing"
    icon = "tags"
    form_class = ServiceItemForm
    columns = [
        Column("code", ltr=True, link=True),
        Column("name_ar"),
        Column("name_en"),
        Column("category"),
        Column("price", num=True),
        Column("vat_applicable"),
        Column("is_active"),
    ]
    search_fields = ["code", "name_ar", "name_en"]
    filters = ["category", "is_active"]
    ordering = ["category", "code"]


class PriceListCrud(Crud):
    model = PriceList
    namespace = "billing"
    icon = "tags"
    form_class = PriceListForm
    formsets = [(_l("Prices"), PriceEntryFormSet)]
    columns = [
        Column("name_ar", link=True),
        Column("is_default"),
        Column("valid_from"),
        Column("valid_to"),
        Column("is_active"),
    ]
    search_fields = ["name_ar", "name_en"]
    inlines = [Inline(_l("Prices"), "items", ["kind", "code", Column("price", num=True)])]


class CompanyCrud(Crud):
    model = InsuranceCompany
    namespace = "billing"
    slug = "company"
    icon = "building-2"
    form_class = InsuranceCompanyForm
    columns = [
        Column("code", ltr=True, link=True),
        Column("name_ar"),
        Column("payer_id", ltr=True),
        Column("price_list"),
        Column("payment_terms_days", num=True),
        Column("is_active"),
    ]
    search_fields = ["code", "name_ar", "name_en", "payer_id"]
    filters = ["is_active"]
    select_related = ["price_list"]


class PlanCrud(Crud):
    model = InsurancePlan
    namespace = "billing"
    slug = "plan"
    icon = "shield-check"
    form_class = InsurancePlanForm
    columns = [
        Column("name", link=True),
        Column("company"),
        Column("coinsurance_percent", num=True),
        Column("max_patient_share", num=True),
        Column("annual_limit", num=True),
        Column("preauth_above", num=True),
        Column("is_active"),
    ]
    search_fields = ["name", "company__name_ar"]
    filters = ["company", "is_active"]
    select_related = ["company"]


class PolicyCrud(Crud):
    model = PatientInsurance
    namespace = "billing"
    slug = "policy"
    icon = "id-card"
    form_class = PatientInsuranceForm
    columns = [
        Column("patient", link=True),
        Column("plan"),
        Column("member_no", ltr=True),
        Column("valid_from"),
        Column("valid_to"),
        Column("is_primary"),
    ]
    search_fields = ["member_no", "policy_no", "patient__mrn", "patient__name_ar"]
    filters = ["plan__company", "is_primary"]
    select_related = ["patient", "plan__company"]

    def get_initial(self, request):
        initial = super().get_initial(request)
        initial.setdefault("valid_to", timezone.localdate().replace(year=timezone.localdate().year + 1))
        return initial


class PreAuthCrud(StatusCrud):
    model = PreAuthorization
    namespace = "billing"
    slug = "preauth"
    icon = "file-check"
    form_class = PreAuthForm
    columns = [
        Column("number", ltr=True, link=True),
        Column("patient"),
        Column("policy"),
        Column("requested_amount", num=True),
        Column("approved_amount", num=True),
        Column("status"),
        Column("approval_no", ltr=True),
        Column("valid_until"),
    ]
    search_fields = ["number", "approval_no", "patient__mrn", "patient__name_ar"]
    filters = ["status", "policy__plan__company"]
    date_filter = "created_at"
    select_related = ["patient", "policy__plan__company"]
    detail_template = "billing/preauth_detail.html"

    def can_edit(self, request, obj):
        return obj.status == "requested" and super().can_edit(request, obj)

    def can_delete(self, request, obj):
        return obj.status == "requested" and super().can_delete(request, obj)

    def extra_detail_context(self, request, obj):
        return {
            "decision_form": PreAuthDecisionForm(request=request, initial={"approved_amount": obj.requested_amount})
        }


@login_required
@permission_required("billing.change_preauthorization", raise_exception=True)
@require_POST
def preauth_decide(request, pk):
    pa = get_object_or_404(PreAuthorization.objects.for_branch(request.branch), pk=pk)
    form = PreAuthDecisionForm(request.POST, request=request)
    if form.is_valid():
        d = form.cleaned_data
        try:
            services.decide_preauth(
                pa, request.user, d["approved_amount"], d["approval_no"], d["valid_until"], d["notes"]
            )
            messages.success(request, _("Decision saved."))
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
    else:
        messages.error(request, _("Check the amount."))
    return redirect("billing:preauth_detail", pa.pk)


# --- claims --------------------------------------------------------------------------------------------------


class ClaimCrud(StatusCrud):
    model = Claim
    namespace = "billing"
    icon = "send"
    allow_create = allow_edit = False
    columns = [
        Column("number", ltr=True, link=True),
        Column("company"),
        Column("period_from"),
        Column("period_to"),
        Column("status"),
        Column("claimed_amount", num=True),
        Column("approved_amount", num=True),
        Column("paid_amount", num=True),
    ]
    search_fields = ["number", "company__name_ar"]
    filters = ["status", "company"]
    date_filter = "created_at"
    select_related = ["company"]
    detail_template = "billing/claim_detail.html"
    list_template = "billing/claim_list.html"

    def can_delete(self, request, obj):
        return obj.status == "draft" and super().can_delete(request, obj)

    def extra_detail_context(self, request, obj):
        return {
            "lines": obj.lines.select_related("invoice__patient", "invoice__policy"),
            "pay_form": ClaimPaymentForm(request=request, initial={"amount": obj.approved_amount - obj.paid_amount}),
        }


@login_required
@permission_required("billing.add_claim", raise_exception=True)
def claim_build(request):
    form = BuildClaimForm(request.POST or None, request=request)
    preview = None
    if form.is_valid():
        d = form.cleaned_data
        branch = default_branch(request)
        if request.POST.get("confirm"):
            try:
                claim = services.build_claim(d["company"], branch, d["date_from"], d["date_to"], request.user)
            except ValidationError as exc:
                messages.error(request, exc.messages[0])
            else:
                messages.success(request, _("Claim %(n)s prepared.") % {"n": claim.number})
                return redirect("billing:claim_detail", claim.pk)
        preview = services.claimable_invoices(d["company"], branch, d["date_from"], d["date_to"])
    return render(
        request,
        "billing/claim_build.html",
        {
            "form": form,
            "preview": preview,
            "preview_total": preview.aggregate(s=Sum("insurer_share"))["s"] if preview is not None else None,
        },
    )


@login_required
@require_POST
def claim_action(request, pk, name):
    claim = get_object_or_404(Claim.objects.for_branch(request.branch), pk=pk)
    user = request.user
    try:
        if name == "submit" and user.has_perm("billing.change_claim"):
            services.submit_claim(claim, user)
            messages.success(request, _("Claim marked as submitted."))
        elif name == "response":
            decisions = {}
            for line in claim.lines.all():
                raw = request.POST.get(f"a_{line.pk}", "").strip()
                if raw:
                    decisions[line.pk] = (_dec(raw), request.POST.get(f"r_{line.pk}", ""))
            services.record_claim_response(claim, user, decisions)
            messages.success(request, _("Insurer response saved."))
        elif name == "pay" and user.has_perm("billing.change_claim"):
            form = ClaimPaymentForm(request.POST, request=request)
            if not form.is_valid():
                raise ValidationError(_("Check the amount."))
            services.record_claim_payment(claim, user, form.cleaned_data["amount"], form.cleaned_data["reference"])
            messages.success(request, _("Payment recorded."))
        else:
            raise PermissionDenied
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect("billing:claim_detail", claim.pk)


@login_required
@permission_required("billing.print_claim", raise_exception=True)
def claim_export(request, pk):
    claim = get_object_or_404(Claim.objects.for_branch(request.branch).select_related("company"), pk=pk)
    headers = [
        _("Invoice"),
        _("Date"),
        _("MRN"),
        _("Patient"),
        _("Member number"),
        _("Policy number"),
        _("Total"),
        _("Patient share"),
        _("Claimed"),
        _("Approved"),
        _("Rejection reason"),
    ]
    rows = [
        [
            ln.invoice.number,
            ln.invoice.issued_at.date() if ln.invoice.issued_at else "",
            ln.invoice.patient.mrn,
            ln.invoice.patient.display_name,
            ln.invoice.policy.member_no,
            ln.invoice.policy.policy_no,
            ln.invoice.total,
            ln.invoice.patient_share,
            ln.claimed_amount,
            ln.approved_amount,
            ln.rejection_reason,
        ]
        for ln in claim.lines.select_related("invoice__patient", "invoice__policy")
    ]
    return xlsx_response(claim.number, headers, rows, title=str(claim.company))
