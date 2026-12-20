import datetime as dt

from celery import shared_task
from django.utils import timezone
from django.utils.translation import gettext as _


@shared_task
def preventive_maintenance_due(days=7):
    """Daily: open preventive tickets for assets coming due and tell the maintenance staff per branch."""
    from apps.notifications.services import notify_users_with_perm

    from .services import schedule_preventive

    made = schedule_preventive(days)
    by_branch = {}
    for t in made:
        by_branch.setdefault(t.branch, []).append(t)
    for branch, tickets in by_branch.items():
        notify_users_with_perm(
            "assets.change_maintenanceticket",
            _("Preventive maintenance due"),
            _("%(n)s assets are due for maintenance within %(d)s days.") % {"n": len(tickets), "d": days},
            url="/assets/ticket/?status=open&kind=preventive",
            level="warning",
            branch=branch,
        )
    return len(made)


@shared_task
def monthly_depreciation():
    """On the first of the month, charge last month's depreciation for every branch."""
    from apps.core.models import Branch

    from .services import run_depreciation

    last = timezone.localdate().replace(day=1) - dt.timedelta(days=1)
    posted = 0
    for branch in Branch.objects.filter(is_active=True):
        entry, _rows = run_depreciation(branch, last.year, last.month)
        posted += bool(entry)
    return posted
