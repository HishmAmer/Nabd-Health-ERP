import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext as _

EXEMPT_PREFIXES = (
    "/accounts/",
    "/static/",
    "/media/",
    "/i18n/",
    "/portal/",
    "/api/",
    "/verify/",
    "/ws/",
    "/queue-display/",
)


class IdleTimeoutMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            now = int(time.time())
            last = request.session.get("last_activity", now)
            if now - last > settings.SESSION_IDLE_TIMEOUT:
                logout(request)
                messages.info(request, _("You were signed out after a period of inactivity."))
                return redirect(settings.LOGIN_URL)
            request.session["last_activity"] = now
        return self.get_response(request)


class EnforceMFAMiddleware:
    """Administrative and financial roles must enrol TOTP before using the system."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (
            user is not None
            and user.is_authenticated
            and not request.path.startswith(EXEMPT_PREFIXES)
            and not request.session.get("mfa_ok")
        ):
            required = settings.MFA_REQUIRED_ROLES
            if required and user.groups.filter(name__in=required).exists():
                from allauth.mfa.models import Authenticator

                if not Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).exists():
                    messages.warning(request, _("Two-factor authentication is required for your role."))
                    return redirect(reverse("mfa_activate_totp"))
            request.session["mfa_ok"] = True
        return self.get_response(request)
