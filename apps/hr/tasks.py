import datetime as dt

from celery import shared_task
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext as _

PERSONAL_REMINDERS = {60, 30, 14, 7, 1, 0}


@shared_task
def license_expiry_alerts(days=None):
    """Daily digest to HR per branch, plus a personal reminder to the employee at fixed milestones."""
    from apps.core.models import Branch
    from apps.notifications.services import notify_user, notify_users_with_perm

    from .selectors import expiring_licenses

    days = days if days is not None else settings.HR_LICENSE_ALERT_DAYS
    today = timezone.localdate()
    sent = 0
    for branch in Branch.objects.filter(is_active=True):
        staff = list(expiring_licenses(branch, days).select_related("user"))
        if not staff:
            continue
        expired = sum(1 for e in staff if e.license_expiry < today)
        notify_users_with_perm(
            "hr.view_employee",
            _("Professional licenses expiring"),
            _("%(n)s licenses expire within %(d)s days, %(x)s already expired.")
            % {"n": len(staff), "d": days, "x": expired},
            "/hr/",
            level="error" if expired else "warning",
            branch=branch,
        )
        sent += 1
        for e in staff:
            left = (e.license_expiry - today).days
            if e.user_id and left in PERSONAL_REMINDERS:
                notify_user(
                    e.user,
                    _("Your professional license expires on %(d)s") % {"d": e.license_expiry.isoformat()},
                    _("Renew it to keep practising."),
                    level="warning",
                )
                sent += 1
    return sent


@shared_task
def close_attendance_day(day=None):
    """Runs after midnight: staff with no punches yesterday are marked absent, on a holiday or off."""
    from .services import close_attendance_day as close_day

    day = dt.date.fromisoformat(day) if day else timezone.localdate() - dt.timedelta(days=1)
    return close_day(day)
