from django.conf import settings

from .branching import allowed_branches, can_see_all_branches
from .models import ClinicSettings
from .navigation import build_navigation


def nabd(request):
    ctx = {"clinic": ClinicSettings.load(), "SITE_URL": settings.SITE_URL}
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and not request.path.startswith("/portal/"):
        ctx.update(
            nav_sections=build_navigation(request),
            current_branch=getattr(request, "branch", None),
            branch_choices=allowed_branches(user),
            can_switch_branch=can_see_all_branches(user),
            unread_notifications=(
                user.in_app_notifications.filter(read_at__isnull=True).count()
                if hasattr(user, "in_app_notifications")
                else 0
            ),
        )
    return ctx
