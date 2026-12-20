from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from apps.core.crud import Action, Column, Crud

from .forms import MessageTemplateForm
from .models import InAppNotification, Message, MessageTemplate
from .services import deliver


@login_required
def inbox(request):
    items = request.user.in_app_notifications.all()[:12]
    return render(request, "notifications/_inbox.html", {"items": items})


@login_required
def open_notification(request, pk):
    note = get_object_or_404(InAppNotification, pk=pk, user=request.user)
    if not note.read_at:
        note.read_at = timezone.now()
        note.save(update_fields=["read_at"])
    local = note.url and url_has_allowed_host_and_scheme(note.url, allowed_hosts={request.get_host()})
    return redirect(note.url if local else "notifications:all")


@login_required
def all_notifications(request):
    page = Paginator(request.user.in_app_notifications.all(), 30).get_page(request.GET.get("page"))
    return render(request, "notifications/all.html", {"page": page})


@login_required
@require_POST
def mark_all_read(request):
    request.user.in_app_notifications.filter(read_at__isnull=True).update(read_at=timezone.now())
    return render(request, "notifications/_inbox.html", {"items": request.user.in_app_notifications.all()[:12]})


@login_required
@require_POST
def resend(request, pk):
    from django.core.exceptions import PermissionDenied

    if not request.user.has_perm("notifications.change_message"):
        raise PermissionDenied
    deliver(get_object_or_404(Message, pk=pk))
    return redirect("notifications:message_detail", pk)


class MessageCrud(Crud):
    model = Message
    namespace = "notifications"
    allow_create = allow_edit = allow_delete = False
    columns = [
        Column("created_at"),
        Column("channel"),
        Column("recipient", ltr=True, link=True),
        Column("template_code", ltr=True),
        Column("status", badge=True, accessor=None),
        Column("attempts", num=True),
    ]
    search_fields = ["recipient", "body", "template_code"]
    filters = ["channel", "status"]
    date_filter = "created_at"
    ordering = ["-created_at"]
    detail_actions = [
        Action(
            _("Send again"),
            "notifications:resend",
            "send",
            "notifications.change_message",
            post=True,
            condition=lambda m: m.status != "sent",
        )
    ]

    def render_cell(self, obj, col):
        if col.field == "status":
            from apps.core.crud import badge

            return badge(obj.status, obj.get_status_display())
        return super().render_cell(obj, col)


class MessageTemplateCrud(Crud):
    model = MessageTemplate
    namespace = "notifications"
    form_class = MessageTemplateForm
    detail_template = "notifications/template_detail.html"
    columns = [
        Column("code", link=True, ltr=True),
        Column("channel"),
        Column("body_ar", sortable=False),
        Column("is_active"),
    ]
    search_fields = ["code", "body_ar", "body_en"]
    filters = ["channel", "is_active"]
    ordering = ["code"]

    def extra_detail_context(self, request, obj):
        from .services import SAMPLE_CONTEXT, render_text

        return {"preview": [(lang, *render_text(obj, SAMPLE_CONTEXT, lang)) for lang in ("ar", "en")]}
