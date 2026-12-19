from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from .models import LoginLog


def _meta(request):
    if request is None:
        return None, ""
    ip = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip() or request.META.get("REMOTE_ADDR")
    return ip or None, request.META.get("HTTP_USER_AGENT", "")[:255]


@receiver(user_logged_in)
def on_login(sender, request, user, **kwargs):
    ip, agent = _meta(request)
    LoginLog.objects.create(user=user, username=user.username, event="login", ip_address=ip, user_agent=agent)


@receiver(user_logged_out)
def on_logout(sender, request, user, **kwargs):
    if user is None:
        return
    ip, agent = _meta(request)
    LoginLog.objects.create(user=user, username=user.username, event="logout", ip_address=ip, user_agent=agent)


@receiver(user_login_failed)
def on_failed(sender, credentials, request=None, **kwargs):
    ip, agent = _meta(request)
    username = (credentials or {}).get("username") or (credentials or {}).get("login") or ""
    LoginLog.objects.create(username=username[:150], event="failed", ip_address=ip, user_agent=agent)
