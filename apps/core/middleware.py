import json

from django.conf import settings
from django.contrib import messages

from .branching import resolve_branch
from .context import reset_current_request, set_current_request


class CurrentRequestMiddleware:
    """Exposes the request to model saves (audit fields) and resolves the working branch."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.branch = resolve_branch(getattr(request, "user", None), getattr(request, "session", None))
        token = set_current_request(request)
        try:
            response = self.get_response(request)
        finally:
            reset_current_request(token)
        if getattr(request, "htmx", False) and not 300 <= response.status_code < 400:
            storage = messages.get_messages(request)
            toasts = [{"level": m.level_tag, "message": str(m)} for m in storage]
            if toasts:
                trigger = {}
                if response.get("HX-Trigger"):
                    try:
                        trigger = json.loads(response["HX-Trigger"])
                    except ValueError:
                        trigger = {response["HX-Trigger"]: None}
                trigger["toast"] = toasts
                response["HX-Trigger"] = json.dumps(trigger)
        return response


class ContentSecurityPolicyMiddleware:
    POLICY = (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline' 'unsafe-eval'; font-src 'self' data:; "
        "connect-src 'self' ws: wss:; frame-ancestors 'none'; form-action 'self'; base-uri 'self'"
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if getattr(settings, "CSP_ENABLED", False) and not request.path.startswith("/api/docs"):
            response.setdefault("Content-Security-Policy", self.POLICY)
        return response


class HealthCheckMiddleware:
    """Answers /healthz before host checks and the HTTPS redirect: load balancers probe over plain HTTP
    with their own Host header."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path != "/healthz":
            return self.get_response(request)
        from django.db import connection
        from django.http import HttpResponse

        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception:
            return HttpResponse("database unavailable", status=503, content_type="text/plain")
        return HttpResponse("ok", content_type="text/plain")
