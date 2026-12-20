import datetime as dt

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.crud import Column, Crud, badge
from apps.core.exports import pdf_response, xlsx_response

from . import services
from .forms import AssetForm, CapitalizeForm, CompleteTicketForm, DepreciationRunForm, DisposeForm, TicketForm
from .models import Asset, AssetCategory, DepreciationEntry, MaintenanceTicket


def _run(request, fn, ok):
    try:
        result = fn()
        messages.success(request, ok)
        return result
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, exc.messages[0] if hasattr(exc, "messages") else (str(exc) or _("Not allowed.")))
    return None


class StatusCrud(Crud):
    def render_cell(self, obj, col):
        if col.field == "status":
            return badge(obj.status, obj.get_status_display())
        return super().render_cell(obj, col)


def _depreciation_history(asset, months=12):
    """Charged months, oldest first, with the book value after each, ending where the projection starts."""
    rows, accumulated = [], 0
    for d in asset.depreciation.select_related("entry").order_by("year", "month"):
        accumulated += d.amount
        rows.append({"period": d.period, "amount": d.amount, "book_value": asset.cost - accumulated, "entry": d.entry})
    return rows[-months:]


class AssetCrud(StatusCrud):
    model = Asset
    namespace = "assets"
    icon = "wrench"
    form_class = AssetForm
    list_template = "assets/asset_list.html"
    detail_template = "assets/asset_detail.html"
    form_sections = [
        (_l("Asset"), ["branch", "name_ar", "name_en", "category", "clinic", "custodian"]),
        (_l("Identification"), ["serial_no", "manufacturer", "model_name", "supplier", "warranty_until"]),
        (
            _l("Cost and depreciation"),
            ["purchase_date", "in_service_date", "cost", "salvage_value", "useful_life_months"],
        ),
        (_l("Maintenance"), ["maintenance_interval_days", "last_maintenance", "notes"]),
    ]
    columns = [
        Column("number", ltr=True, link=True),
        Column("name_ar", link=True),
        Column("category"),
        Column("clinic"),
        Column("serial_no", ltr=True),
        Column("cost", num=True),
        Column("book_value", _l("Book value"), num=True, sortable=False),
        Column("next_maintenance"),
        Column("status", badge=True),
    ]
    search_fields = ["number", "name_ar", "name_en", "serial_no", "manufacturer", "model_name"]
    filters = ["category", "status", "clinic"]
    select_related = ["category", "clinic", "branch"]
    ordering = ["number"]
    allow_delete = False

    def can_edit(self, request, obj):
        return obj.status != "disposed" and super().can_edit(request, obj)

    def on_saved(self, request, obj, created):
        changed = obj.next_maintenance
        services.prepare_new_asset(obj)
        if created or changed != obj.next_maintenance or obj.useful_life_months:
            obj.save()

    def extra_detail_context(self, request, obj):
        return {
            "history": _depreciation_history(obj),
            "upcoming": services.projection(obj, months=6),
            "tickets": obj.tickets.order_by("-created_at")[:10],
            "capitalize_form": CapitalizeForm(),
            "dispose_form": DisposeForm(),
            "can_approve": request.user.has_perm("assets.approve_asset"),
        }


class CategoryCrud(Crud):
    model = AssetCategory
    namespace = "assets"
    slug = "category"
    icon = "tags"
    fields = ["code", "name_ar", "name_en", "useful_life_months", "maintenance_interval_days"]
    columns = [
        Column("code", ltr=True, link=True),
        Column("name_ar"),
        Column("useful_life_months", num=True),
        Column("maintenance_interval_days", num=True),
    ]
    ordering = ["code"]


class TicketCrud(StatusCrud):
    model = MaintenanceTicket
    namespace = "assets"
    slug = "ticket"
    icon = "hammer"
    form_class = TicketForm
    detail_template = "assets/ticket_detail.html"
    columns = [
        Column("number", ltr=True, link=True),
        Column("asset"),
        Column("kind"),
        Column("priority", badge=True),
        Column("scheduled_for"),
        Column("created_at", _l("Reported")),
        Column("status", badge=True),
    ]
    search_fields = ["number", "asset__name_ar", "asset__number", "description"]
    filters = ["status", "kind", "priority", "asset__category"]
    date_filter = "created_at"
    select_related = ["asset", "vendor", "reported_by"]
    ordering = ["-created_at"]
    allow_delete = False

    def render_cell(self, obj, col):
        if col.field == "priority":
            tone = {"urgent": "critical", "high": "pending"}.get(obj.priority, obj.priority)
            return badge(tone, obj.get_priority_display())
        return super().render_cell(obj, col)

    def can_edit(self, request, obj):
        return obj.is_open and request.user.has_perm("assets.change_maintenanceticket")

    def on_saved(self, request, obj, created):
        if created:
            obj.reported_by = request.user
            obj.save(update_fields=["reported_by"])
        services.ticket_opened(obj)

    def extra_detail_context(self, request, obj):
        return {"complete_form": CompleteTicketForm()}


class DepreciationCrud(Crud):
    model = DepreciationEntry
    namespace = "assets"
    slug = "depreciation"
    icon = "trending-down"
    allow_create = allow_edit = allow_delete = False
    list_template = "assets/depreciation_list.html"
    columns = [
        Column("period", _l("Month"), sortable=False),
        Column("asset", link=True),
        Column("amount", num=True),
        Column("entry", _l("Journal entry"), ltr=True),
    ]
    search_fields = ["asset__number", "asset__name_ar"]
    filters = ["year", "month", "asset__category"]
    select_related = ["asset", "entry"]
    ordering = ["-year", "-month", "asset__number"]

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        branch = getattr(request, "branch", None)
        return qs.filter(asset__branch=branch) if branch is not None else qs


# --- function views -----------------------------------------------------------------------------
@login_required
@permission_required("assets.view_asset", raise_exception=True)
def home(request):
    branch = request.branch
    today = timezone.localdate()
    assets = Asset.objects.for_branch(branch).select_related("category", "clinic")
    tickets = MaintenanceTicket.objects.for_branch(branch).select_related("asset")
    return render(
        request,
        "assets/home.html",
        {
            "summary": services.asset_summary(branch),
            "open_tickets": tickets.filter(status__in=["open", "in_progress"]).order_by("-priority", "created_at")[:10],
            "due": assets.exclude(status="disposed")
            .filter(next_maintenance__lte=today + dt.timedelta(days=30))
            .order_by("next_maintenance")[:10],
            "warranty": assets.exclude(status="disposed")
            .filter(warranty_until__range=(today, today + dt.timedelta(days=60)))
            .order_by("warranty_until")[:6],
            "today": today,
        },
    )


def _asset(request, pk):
    return get_object_or_404(AssetCrud().get_queryset(request), pk=pk)


@login_required
@require_POST
def asset_capitalize(request, pk):
    asset = _asset(request, pk)
    form = CapitalizeForm(request.POST)
    if form.is_valid():
        _run(
            request,
            lambda: services.capitalize(asset, request.user, form.cleaned_data["paid_from"]),
            _("Purchase recorded in the accounts."),
        )
    return redirect("assets:asset_detail", pk)


@login_required
@require_POST
def asset_dispose(request, pk):
    asset = _asset(request, pk)
    form = DisposeForm(request.POST)
    if not form.is_valid():
        messages.error(request, next(iter(form.errors.values()))[0])
    else:
        d = form.cleaned_data
        _run(
            request,
            lambda: services.dispose(asset, request.user, d["date"], d["proceeds"], d["reason"], d["received_in"]),
            _("Asset disposed."),
        )
    return redirect("assets:asset_detail", pk)


@login_required
@permission_required("assets.print_asset", raise_exception=True)
def asset_label(request, pk):
    from apps.core.qr import qr_svg

    asset = _asset(request, pk)
    url = request.build_absolute_uri(reverse("assets:ticket_create") + f"?asset={asset.pk}")
    return pdf_response(
        f"{asset.number}-label", "assets/pdf/label.html", {"asset": asset, "qr": qr_svg(url, box_size=3)}, request
    )


@login_required
@permission_required("assets.print_asset", raise_exception=True)
def register(request):
    as_of = timezone.localdate()
    assets = AssetCrud().get_queryset(request).exclude(status="disposed").order_by("category__code", "number")
    if request.GET.get("export") == "pdf":
        return pdf_response("asset-register", "assets/pdf/register.html", {"assets": assets, "as_of": as_of}, request)
    rows = [
        (
            a.number,
            a.name_ar,
            str(a.category),
            str(a.clinic or ""),
            a.serial_no,
            a.in_service_date,
            a.cost,
            a.accumulated_depreciation,
            a.book_value,
            a.get_status_display(),
        )
        for a in assets
    ]
    headers = [
        _("Number"),
        _("Name"),
        _("Category"),
        _("Location"),
        _("Serial number"),
        _("In service from"),
        _("Cost"),
        _("Accumulated depreciation"),
        _("Book value"),
        _("Status"),
    ]
    return xlsx_response("asset-register", headers, rows, title=_("Asset register"))


def _ticket(request, pk):
    return get_object_or_404(TicketCrud().get_queryset(request), pk=pk)


@login_required
@require_POST
def ticket_action(request, pk, action):
    ticket = _ticket(request, pk)
    if action == "start":
        _run(request, lambda: services.start_ticket(ticket, request.user), _("Work started."))
    elif action == "cancel":
        _run(request, lambda: services.cancel_ticket(ticket, request.user), _("Ticket cancelled."))
    elif action == "complete":
        form = CompleteTicketForm(request.POST)
        if not form.is_valid():
            messages.error(request, next(iter(form.errors.values()))[0])
        else:
            d = form.cleaned_data
            _run(
                request,
                lambda: services.complete_ticket(ticket, request.user, d["resolution"], d["cost"], d["paid_from"]),
                _("Ticket closed."),
            )
    else:
        raise Http404
    return redirect("assets:ticket_detail", pk)


@login_required
@permission_required("assets.add_depreciationentry", raise_exception=True)
def depreciation_run(request):
    from apps.core.branching import default_branch

    form = DepreciationRunForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        branch = default_branch(request)
        try:
            entry, rows = services.run_depreciation(
                branch, form.cleaned_data["year"], form.cleaned_data["month"], request.user
            )
            if entry:
                messages.success(
                    request,
                    _("%(n)s assets depreciated, entry %(e)s.") % {"n": len(rows), "e": entry.number},
                )
            else:
                messages.info(request, _("Nothing left to depreciate for this month."))
            return redirect("assets:depreciation_list")
        except ValidationError as exc:
            form.add_error(None, exc)
    return render(request, "assets/depreciation_run.html", {"form": form, "branch": default_branch(request)})
