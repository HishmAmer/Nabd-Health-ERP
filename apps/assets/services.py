"""Fixed assets: capitalisation, straight-line depreciation, disposal and maintenance."""

import calendar
import datetime as dt
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import Asset, DepreciationEntry, MaintenanceTicket

ZERO = Decimal("0")
PAYMENT_ACCOUNTS = {"AP", "CASH", "BANK"}


def _need(user, perm):
    if user is not None and not user.has_perm(perm):
        raise PermissionDenied


def month_end(year, month):
    return dt.date(year, month, calendar.monthrange(year, month)[1])


def _first_month(asset):
    """Depreciation starts the month after the asset enters service (no part-month charge)."""
    d = asset.in_service_date
    return (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)


def prepare_new_asset(asset):
    if not asset.useful_life_months:
        asset.useful_life_months = asset.category.useful_life_months
    if not asset.maintenance_interval_days:
        asset.maintenance_interval_days = asset.category.maintenance_interval_days
    if asset.maintenance_interval_days and not asset.next_maintenance:
        start = asset.last_maintenance or asset.in_service_date
        asset.next_maintenance = start + dt.timedelta(days=asset.maintenance_interval_days)
    if asset.salvage_value > asset.cost:
        raise ValidationError(_("The salvage value is more than the cost."))
    return asset


# --- accounting --------------------------------------------------------------------------------
@transaction.atomic
def capitalize(asset, user, paid_from="AP"):
    """Record the purchase: Dr fixed assets, Cr the supplier, bank or cash."""
    _need(user, "assets.approve_asset")
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.acquisition_entry_id:
        raise ValidationError(_("The asset is already recorded in the accounts."))
    if paid_from not in PAYMENT_ACCOUNTS:
        raise ValidationError(_("Choose how the asset was paid for."))
    from apps.finance.services import post_entry

    asset.acquisition_entry = post_entry(
        branch=asset.branch,
        date=asset.purchase_date,
        description=_("Asset purchase %(a)s") % {"a": asset},
        lines=[{"account": "FIXED_ASSETS", "debit": asset.cost}, {"account": paid_from, "credit": asset.cost}],
        source=("assets.asset", asset.pk),
        reference=asset.number,
        user=user,
        kind="auto",
    )
    asset.save(update_fields=["acquisition_entry", "updated_at"])
    return asset


def depreciation_for(asset, year, month, accumulated=None):
    accumulated = asset.accumulated_depreciation if accumulated is None else accumulated
    if (year, month) < _first_month(asset):
        return ZERO
    if asset.status == "disposed" and asset.disposed_on and asset.disposed_on <= month_end(year, month):
        return ZERO
    remaining = asset.depreciable - accumulated
    if remaining <= 0:
        return ZERO
    first_year, first_month = _first_month(asset)
    index = (year * 12 + month) - (first_year * 12 + first_month)
    if index >= asset.useful_life_months - 1:
        return remaining  # the final month absorbs rounding and any missed months
    return min(asset.monthly_depreciation, remaining)


@transaction.atomic
def run_depreciation(branch, year, month, user=None):
    """Charge one month for every asset of the branch. Re-running only picks up assets not charged yet."""
    _need(user, "assets.add_depreciationentry")
    if dt.date(year, month, 1) > timezone.localdate():
        raise ValidationError(_("You cannot depreciate a future month."))
    done = set(DepreciationEntry.objects.filter(year=year, month=month).values_list("asset_id", flat=True))
    assets = (
        Asset.objects.select_for_update()
        .filter(branch=branch, in_service_date__lt=dt.date(year, month, 1))
        .exclude(pk__in=done)
        .exclude(status="disposed", disposed_on__lte=month_end(year, month))
    )
    rows = []
    for asset in assets:
        amount = depreciation_for(asset, year, month)
        if amount > 0:
            rows.append((asset, amount))
    if not rows:
        return None, []
    total = sum(a for _x, a in rows)
    from apps.finance.services import post_entry

    entry = post_entry(
        branch=branch,
        date=month_end(year, month),
        description=_("Depreciation %(p)s") % {"p": f"{year}-{month:02d}"},
        lines=[{"account": "DEPRECIATION", "debit": total}, {"account": "ACC_DEPRECIATION", "credit": total}],
        reference=f"DEP-{year}-{month:02d}",
        user=user,
    )
    entries = []
    for asset, amount in rows:
        entries.append(
            DepreciationEntry.objects.create(
                asset=asset, year=year, month=month, amount=amount, entry=entry, created_by=user
            )
        )
        asset.accumulated_depreciation += amount
        asset.save(update_fields=["accumulated_depreciation", "updated_at"])
    return entry, entries


@transaction.atomic
def dispose(asset, user, date=None, proceeds=ZERO, reason="", received_in="CASH"):
    """Remove the asset: clear its cost and accumulated depreciation; the difference is a gain or loss."""
    _need(user, "assets.approve_asset")
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.status == "disposed":
        raise ValidationError(_("The asset is already disposed."))
    if not reason:
        raise ValidationError(_("Enter the reason for disposal."))
    if received_in not in {"CASH", "BANK"}:
        raise ValidationError(_("Choose where the proceeds were received."))
    if asset.tickets.filter(status__in=["open", "in_progress"]).exists():
        raise ValidationError(_("Close the open maintenance tickets first."))
    date = date or timezone.localdate()
    proceeds = Decimal(proceeds or 0)
    gain = proceeds + asset.accumulated_depreciation - asset.cost
    from apps.finance.services import post_entry

    asset.disposal_entry = post_entry(
        branch=asset.branch,
        date=date,
        description=_("Asset disposal %(a)s") % {"a": asset},
        lines=[
            {"account": "ACC_DEPRECIATION", "debit": asset.accumulated_depreciation},
            {"account": received_in, "debit": proceeds},
            {"account": "FIXED_ASSETS", "credit": asset.cost},
            {"account": "ASSET_DISPOSAL", "credit": gain},  # negative gain moves to the debit side
        ],
        source=("assets.asset.disposal", asset.pk),
        reference=asset.number,
        user=user,
    )
    asset.status, asset.disposed_on = "disposed", date
    asset.disposal_proceeds, asset.disposal_reason = proceeds, reason
    asset.next_maintenance = None
    asset.save()
    return asset


# --- maintenance -------------------------------------------------------------------------------
def _sync_asset_status(asset):
    if asset.status == "disposed":
        return
    down = asset.tickets.filter(status__in=["open", "in_progress"], takes_out_of_service=True).exists()
    status = "maintenance" if down else "active"
    if asset.status != status:
        asset.status = status
        asset.save(update_fields=["status", "updated_at"])


def ticket_opened(ticket):
    """Called after a ticket is saved from the form."""
    if ticket.asset.status == "disposed":
        raise ValidationError(_("The asset is disposed."))
    _sync_asset_status(ticket.asset)
    if ticket.kind == "corrective":
        from apps.notifications.services import notify_users_with_perm

        transaction.on_commit(
            lambda: notify_users_with_perm(
                "assets.change_maintenanceticket",
                _("Repair requested: %(a)s") % {"a": ticket.asset.name},
                ticket.description[:200],
                url=f"/assets/ticket/{ticket.pk}/",
                level="error" if ticket.priority == "urgent" else "warning",
                branch=ticket.branch,
            )
        )


def start_ticket(ticket, user):
    _need(user, "assets.change_maintenanceticket")
    if ticket.status != "open":
        raise ValidationError(_("Only open tickets can be started."))
    ticket.status, ticket.started_at = "in_progress", timezone.now()
    ticket.save(update_fields=["status", "started_at", "updated_at"])
    return ticket


@transaction.atomic
def complete_ticket(ticket, user, resolution, cost=ZERO, paid_from=""):
    _need(user, "assets.change_maintenanceticket")
    ticket = MaintenanceTicket.objects.select_for_update().select_related("asset").get(pk=ticket.pk)
    if not ticket.is_open:
        raise ValidationError(_("The ticket is already closed."))
    if not resolution.strip():
        raise ValidationError(_("Describe the work done."))
    cost = Decimal(cost or 0)
    if cost < 0:
        raise ValidationError(_("Enter a positive amount."))
    if cost and paid_from not in PAYMENT_ACCOUNTS:
        raise ValidationError(_("Choose how the cost was paid."))
    now = timezone.now()
    ticket.status, ticket.completed_at = "done", now
    ticket.started_at = ticket.started_at or now
    ticket.resolution, ticket.cost, ticket.paid_from = resolution, cost, paid_from if cost else ""
    if cost:
        from apps.finance.services import post_entry

        ticket.entry = post_entry(
            branch=ticket.branch,
            description=_("Maintenance %(t)s · %(a)s") % {"t": ticket.number, "a": ticket.asset.name},
            lines=[{"account": "MAINTENANCE", "debit": cost}, {"account": paid_from, "credit": cost}],
            source=("assets.maintenanceticket", ticket.pk),
            reference=ticket.number,
            user=user,
        )
    ticket.save()
    asset = ticket.asset
    if ticket.kind in {"preventive", "calibration"}:
        today = timezone.localdate()
        asset.last_maintenance = today
        if asset.maintenance_interval_days:
            asset.next_maintenance = today + dt.timedelta(days=asset.maintenance_interval_days)
        asset.save(update_fields=["last_maintenance", "next_maintenance", "updated_at"])
    _sync_asset_status(asset)
    return ticket


def cancel_ticket(ticket, user):
    _need(user, "assets.change_maintenanceticket")
    if not ticket.is_open:
        raise ValidationError(_("The ticket is already closed."))
    ticket.status = "cancelled"
    ticket.save(update_fields=["status", "updated_at"])
    _sync_asset_status(ticket.asset)
    return ticket


def schedule_preventive(days=7, today=None):
    """Open a preventive ticket for each asset due within ``days`` that does not have one yet."""
    today = today or timezone.localdate()
    due = Asset.objects.filter(
        status__in=["active", "maintenance"],
        maintenance_interval_days__gt=0,
        next_maintenance__lte=today + dt.timedelta(days=days),
    ).exclude(tickets__kind="preventive", tickets__status__in=["open", "in_progress"])
    made = []
    for asset in due.select_related("branch"):
        made.append(
            MaintenanceTicket.objects.create(
                branch=asset.branch,
                asset=asset,
                kind="preventive",
                description=_("Scheduled preventive maintenance"),
                scheduled_for=asset.next_maintenance,
            )
        )
    return made


def asset_summary(branch=None):
    qs = Asset.objects.for_branch(branch).exclude(status="disposed")
    totals = qs.aggregate(cost=Sum("cost"), acc=Sum("accumulated_depreciation"))
    cost, acc = totals["cost"] or ZERO, totals["acc"] or ZERO
    today = timezone.localdate()
    return {
        "count": qs.count(),
        "cost": cost,
        "book_value": cost - acc,
        "down": qs.filter(status__in=["maintenance", "out_of_order"]).count(),
        "due": qs.filter(next_maintenance__lte=today + dt.timedelta(days=7)).count(),
        "warranty_ending": qs.filter(warranty_until__range=(today, today + dt.timedelta(days=60))).count(),
        "open_tickets": MaintenanceTicket.objects.for_branch(branch)
        .filter(Q(status="open") | Q(status="in_progress"))
        .count(),
    }


def projection(asset, months=12):
    """Upcoming monthly charges from the next uncharged month, for the asset page."""
    last = asset.depreciation.order_by("-year", "-month").first()
    year, month = (last.year, last.month) if last else _first_month(asset)
    if last:
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    accumulated, rows = asset.accumulated_depreciation, []
    while len(rows) < months and asset.status != "disposed":
        amount = depreciation_for(asset, year, month, accumulated)
        if amount <= 0:
            break
        accumulated += amount
        rows.append({"period": f"{year}-{month:02d}", "amount": amount, "book_value": asset.cost - accumulated})
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return rows
