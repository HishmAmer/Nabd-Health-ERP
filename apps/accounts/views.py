from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _

from apps.core.crud import Column, Crud

from .forms import UserForm
from .models import LoginLog, User


class UserCrud(Crud):
    model = User
    namespace = "accounts"
    form_class = UserForm
    icon = "user-cog"
    columns = [
        Column("username", link=True, ltr=True),
        Column("display_name", _("Name"), sortable=False),
        Column("roles", _("Roles"), accessor=lambda u: "، ".join(u.role_labels), sortable=False),
        Column("branch"),
        Column("last_login", _("Last sign-in")),
        Column("is_active", _("Active")),
    ]
    search_fields = ["username", "first_name", "last_name", "full_name_ar", "phone", "email"]
    filters = ["branch", "is_active", "groups"]
    select_related = ["branch"]
    prefetch_related = ["groups"]
    ordering = ["username"]
    detail_fields = [
        "username",
        "full_name_ar",
        "first_name",
        "last_name",
        "email",
        "phone",
        "branch",
        "all_branches",
        "is_active",
        "last_login",
        "date_joined",
    ]
    allow_delete = False

    def get_queryset(self, request):
        qs = User.objects.select_related("branch").prefetch_related("groups")
        if request.branch is not None:
            qs = qs.filter(branch=request.branch)
        return qs

    def filter_specs(self, request):
        specs = super().filter_specs(request)
        from .roles import ROLE_LABELS

        for s in specs:
            if s["name"] == "groups":
                s["label"] = _("Role")
                s["options"] = [(v, ROLE_LABELS.get(lbl, lbl)) for v, lbl in s["options"]]
        return specs

    def extra_detail_context(self, request, obj):
        return {"extra_panel": "accounts/_user_logs.html", "logs": obj.login_logs.all()[:15]}


class LoginLogCrud(Crud):
    model = LoginLog
    namespace = "accounts"
    slug = "loginlog"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("created_at"),
        Column("username", ltr=True),
        Column("event", badge=True, accessor=None),
        Column("ip_address", ltr=True),
        Column("user_agent", sortable=False),
    ]
    search_fields = ["username", "ip_address"]
    filters = ["event"]
    date_filter = "created_at"
    ordering = ["-created_at"]

    def get_queryset(self, request):
        return LoginLog.objects.all()


@login_required
def profile(request):
    from allauth.mfa.models import Authenticator

    has_totp = Authenticator.objects.filter(user=request.user, type=Authenticator.Type.TOTP).exists()
    return render(request, "accounts/profile.html", {"has_totp": has_totp})
