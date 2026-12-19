from celery import shared_task
from django.utils.translation import gettext as _


@shared_task
def expiry_and_reorder_alerts(days=90):
    """Daily in-app digest per branch for pharmacists and storekeepers."""
    from apps.core.models import Branch
    from apps.inventory.selectors import low_stock, near_expiry
    from apps.notifications.services import notify_users_with_perm

    sent = 0
    for branch in Branch.objects.filter(is_active=True):
        expiring = near_expiry(branch, days).count()
        low = low_stock(branch).count()
        if expiring:
            notify_users_with_perm(
                "inventory.view_stockbatch",
                _("Batches close to expiry"),
                _("%(n)s batches expire within %(d)s days.") % {"n": expiring, "d": days},
                "/inventory/expiry/",
                level="warning",
                branch=branch,
            )
            sent += 1
        if low:
            notify_users_with_perm(
                "inventory.view_item",
                _("Items below reorder level"),
                _("%(n)s items need reordering.") % {"n": low},
                "/inventory/stock/?low=1",
                level="warning",
                branch=branch,
            )
            sent += 1
    return sent
