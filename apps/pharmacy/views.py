import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.accounts.models import User
from apps.core.branching import default_branch
from apps.core.crud import Column, Crud, badge
from apps.core.exports import pdf_response
from apps.core.forms import StyledModelForm
from apps.emr.models import Prescription
from apps.inventory.models import Item, StockBatch
from apps.inventory.selectors import low_stock, near_expiry
from apps.patients.models import Patient

from . import services
from .models import ControlledDrugEntry, Dispense, DrugInteraction, PharmacyReturn


class DrugInteractionForm(StyledModelForm):
    class Meta:
        model = DrugInteraction
        fields = ["drug_a", "drug_b", "severity", "description"]


class DispenseCrud(Crud):
    model = Dispense
    namespace = "pharmacy"
    icon = "pill"
    allow_create = allow_edit = allow_delete = False
    detail_template = "pharmacy/dispense_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("created_at", _l("Time")),
        Column("kind"),
        Column("customer", _l("Patient / customer"), accessor=lambda d: d.customer, sortable=False),
        Column("prescription"),
        Column("total", num=True),
        Column("status"),
    ]
    search_fields = ["number", "patient__name_ar", "patient__mrn", "customer_name", "prescription__number"]
    filters = ["kind", "status"]
    date_filter = "created_at"
    select_related = ["patient", "prescription"]

    def render_cell(self, obj, col):
        if col.field == "status":
            return badge("completed" if obj.status == "completed" else "partial", obj.get_status_display())
        return super().render_cell(obj, col)

    def extra_detail_context(self, request, obj):
        return {"lines": obj.lines.select_related("item", "batch"), "returns": obj.returns.all()}


class ReturnCrud(Crud):
    model = PharmacyReturn
    namespace = "pharmacy"
    slug = "return"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("number", ltr=True, link=True),
        Column("created_at"),
        Column("dispense"),
        Column("reason"),
        Column("total", num=True),
    ]
    search_fields = ["number", "dispense__number", "reason"]
    date_filter = "created_at"
    select_related = ["dispense"]


class ControlledCrud(Crud):
    model = ControlledDrugEntry
    namespace = "pharmacy"
    slug = "controlled"
    icon = "shield-alert"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("created_at"),
        Column("item"),
        Column("batch", accessor=lambda e: e.batch.batch_no if e.batch else "", sortable=False),
        Column("kind"),
        Column("quantity", num=True),
        Column("balance_after", num=True),
        Column("patient"),
        Column("prescriber"),
        Column("reference", ltr=True),
        Column("created_by"),
        Column("witness"),
    ]
    search_fields = ["item__name_ar", "reference", "patient__name_ar", "patient__mrn"]
    filters = ["kind", "item"]
    date_filter = "created_at"
    select_related = ["item", "batch", "patient", "prescriber", "created_by", "witness"]
    ordering = ["-created_at", "-pk"]

    def get_queryset(self, request):
        qs = ControlledDrugEntry.objects.select_related(*self.select_related)
        return qs.filter(branch=request.branch) if request.branch is not None else qs


class InteractionCrud(Crud):
    model = DrugInteraction
    namespace = "pharmacy"
    slug = "interaction"
    form_class = DrugInteractionForm
    columns = [Column("drug_a", link=True), Column("drug_b"), Column("severity"), Column("description")]
    search_fields = ["drug_a", "drug_b", "description"]
    filters = ["severity"]
    ordering = ["drug_a", "drug_b"]

    def render_cell(self, obj, col):
        if col.field == "severity":
            tone = {"minor": "info", "moderate": "pending", "major": "cancelled", "contraindicated": "cancelled"}
            return badge(tone[obj.severity], obj.get_severity_display())
        return super().render_cell(obj, col)


@login_required
@permission_required("pharmacy.view_dispense", raise_exception=True)
def home(request):
    branch = request.branch
    queue = (
        Prescription.objects.for_branch(branch)
        .filter(status__in=["active", "partially_dispensed"])
        .select_related("patient", "doctor")
        .annotate(n=Count("items"))
        .order_by("created_at")
    )
    today = Dispense.objects.for_branch(branch).filter(created_at__date=timezone.localdate())
    stats = today.aggregate(count=Count("id"), revenue=Sum("total"), otc_revenue=Sum("total", filter=Q(kind="otc")))
    q = request.GET.get("q", "").strip()
    if q:
        queue = queue.filter(
            Q(number__icontains=q)
            | Q(patient__name_ar__icontains=q)
            | Q(patient__mrn__iexact=q)
            | Q(patient__mobile__icontains=q)
        )
    ctx = {
        "queue": queue[:100],
        "stats": stats,
        "q": q,
        "low_count": low_stock(branch).filter(is_drug=True).count(),
        "expiring_count": near_expiry(branch, 90).filter(item__is_drug=True).count(),
    }
    if request.headers.get("HX-Target") == "rx-queue":
        return render(request, "pharmacy/_queue.html", ctx)
    return render(request, "pharmacy/home.html", ctx)


def _available(items, warehouse):
    rows = (
        StockBatch.objects.filter(item__in=items, warehouse=warehouse, quantity__gt=0)
        .filter(Q(expiry_date__isnull=True) | Q(expiry_date__gte=timezone.localdate()))
        .values("item")
        .annotate(q=Sum("quantity"))
    )
    return {r["item"]: r["q"] for r in rows}


@login_required
@permission_required("pharmacy.add_dispense", raise_exception=True)
def dispense_rx(request, pk):
    rx = get_object_or_404(Prescription.objects.for_branch(request.branch).select_related("patient", "doctor"), pk=pk)
    try:
        warehouse = services.pharmacy_warehouse(rx.branch)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("pharmacy:home")
    items = list(rx.items.select_related("item"))
    if request.method == "POST":
        quantities = {pi.pk: request.POST.get(f"q_{pi.pk}", "").strip() for pi in items}
        witness = None
        if request.POST.get("witness"):
            witness = User.objects.filter(pk=request.POST["witness"], is_active=True).first()
        try:
            quantities = {k: Decimal(v) for k, v in quantities.items() if v}
            d = services.dispense_prescription(
                rx, request.user, quantities, warehouse, witness, request.POST.get("notes", "")
            )
        except InvalidOperation:
            messages.error(request, _("Quantities must be numbers."))
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            messages.success(request, _("Dispensed %(number)s.") % {"number": d.number})
            return redirect("pharmacy:dispense_detail", d.pk)
    stock = _available([pi.item for pi in items], warehouse)
    for pi in items:
        pi.available = stock.get(pi.item_id, Decimal("0"))
        pi.suggested = min(pi.remaining_quantity, pi.available)
    needs_witness = any(pi.item.is_controlled for pi in items)
    witnesses = (
        User.objects.filter(is_active=True)
        .exclude(pk=request.user.pk)
        .filter(Q(branch=rx.branch) | Q(all_branches=True))
        .order_by("username")
        if needs_witness
        else []
    )
    allergies = rx.patient.allergies.filter(kind="drug")
    return render(
        request,
        "pharmacy/dispense_rx.html",
        {
            "rx": rx,
            "items": items,
            "warehouse": warehouse,
            "needs_witness": needs_witness,
            "witnesses": witnesses,
            "allergies": allergies,
        },
    )


@login_required
@permission_required("pharmacy.add_dispense", raise_exception=True)
def otc(request):
    branch = default_branch(request)
    if request.method == "POST":
        try:
            raw = json.loads(request.POST.get("lines") or "[]")
            ids = [int(r["item"]) for r in raw]
            items = {i.pk: i for i in Item.objects.filter(pk__in=ids)}
            lines = [(items[int(r["item"])], Decimal(str(r["quantity"]))) for r in raw if int(r["item"]) in items]
        except (ValueError, KeyError, TypeError, InvalidOperation):
            lines = []
        patient = Patient.objects.filter(pk=request.POST.get("patient") or 0).first()
        try:
            sale = services.sell_otc(
                request.user, lines, branch, patient=patient, customer_name=request.POST.get("customer_name", "")[:120]
            )
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            messages.success(request, _("Sale %(number)s recorded.") % {"number": sale.number})
            return redirect("pharmacy:dispense_detail", sale.pk)
    return render(request, "pharmacy/otc.html", {})


@login_required
@permission_required("pharmacy.add_dispense", raise_exception=True)
def otc_search(request):
    q = request.GET.get("q", "").strip()
    items = []
    if len(q) >= 2:
        try:
            warehouse = services.pharmacy_warehouse(default_branch(request))
        except ValidationError:
            warehouse = None
        qs = Item.objects.filter(is_active=True, otc_allowed=True, is_controlled=False).filter(
            Q(name_ar__icontains=q)
            | Q(name_en__icontains=q)
            | Q(generic_name__icontains=q)
            | Q(barcode=q)
            | Q(sku__iexact=q)
        )[:12]
        stock = _available(list(qs), warehouse) if warehouse else {}
        items = [
            {
                "id": i.pk,
                "label": str(i),
                "price": str(i.sale_price),
                "vat": i.vat_applicable,
                "stock": float(stock.get(i.pk, 0)),
            }
            for i in qs
        ]
    return render(request, "pharmacy/_otc_results.html", {"items": items})


@login_required
@permission_required("pharmacy.add_pharmacyreturn", raise_exception=True)
@require_POST
def return_view(request, pk):
    dispense = get_object_or_404(Dispense.objects.for_branch(request.branch), pk=pk)
    quantities = {}
    for key, val in request.POST.items():
        if key.startswith("r_") and key[2:].isdigit() and val.strip():
            try:
                quantities[int(key[2:])] = Decimal(val)
            except InvalidOperation:
                messages.error(request, _("Quantities must be numbers."))
                return redirect("pharmacy:dispense_detail", pk)
    try:
        ret = services.return_items(dispense, request.user, quantities, request.POST.get("reason", ""))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, _("Return %(number)s recorded.") % {"number": ret.number})
    return redirect("pharmacy:dispense_detail", pk)


@login_required
@permission_required("pharmacy.print_dispense", raise_exception=True)
def receipt_pdf(request, pk):
    d = get_object_or_404(Dispense.objects.for_branch(request.branch).select_related("patient", "prescription"), pk=pk)
    return pdf_response(
        d.number, "pharmacy/pdf/receipt.html", {"d": d, "lines": d.lines.select_related("item")}, request
    )
