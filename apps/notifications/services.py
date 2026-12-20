from asgiref.sync import async_to_sync
from django.conf import settings
from django.db import transaction
from django.template import Context, Template, TemplateSyntaxError
from django.utils import timezone
from django.utils.module_loading import import_string

from .backends import DeliveryError
from .defaults import DEFAULT_TEMPLATES
from .models import InAppNotification, Message, MessageTemplate

MAX_ATTEMPTS = 5

# Example values for template previews; the keys match what the senders pass.
SAMPLE_CONTEXT = {
    "patient": "محمد أحمد",
    "doctor": "د. سارة العتيبي",
    "clinic": "عيادة الباطنة",
    "date": "2026-12-24",
    "time": "10:30",
    "number": "APT-2026-000123",
    "code": "482913",
    "total": "345.00",
}


def get_backend(channel):
    return import_string(settings.NOTIFICATION_BACKENDS[channel])()


def render_text(tpl, context, language="ar"):
    body = tpl.body_en if language == "en" and tpl.body_en else tpl.body_ar
    subject = tpl.subject_en if language == "en" and tpl.subject_en else tpl.subject_ar
    return Template(subject).render(Context(context)), Template(body).render(Context(context))


def render_template(code, channel, context, language="ar"):
    tpl = MessageTemplate.objects.filter(code=code, channel=channel, is_active=True).first()
    if tpl:
        try:
            return render_text(tpl, context, language)
        except TemplateSyntaxError:
            pass  # a broken custom template must not stop the message; fall back to the built-in text
    texts = DEFAULT_TEMPLATES.get(code, {"ar": code, "en": code})
    return "", Template(texts.get(language) or texts["ar"]).render(Context(context))


def queue_message(channel, recipient, code, context, language="ar", user=None):
    """Store the message and dispatch it after the surrounding transaction commits."""
    if not recipient:
        return None
    subject, body = render_template(code, channel, context, language)
    msg = Message.objects.create(
        channel=channel, recipient=recipient, subject=subject, body=body, template_code=code, user=user
    )
    from .tasks import send_message_task

    transaction.on_commit(lambda: send_message_task.delay(msg.pk))
    return msg


def deliver(message):
    if message.status == "sent":
        return message
    message.attempts += 1
    try:
        message.provider_id = str(get_backend(message.channel).send(message) or "")[:120]
        message.status, message.sent_at, message.last_error = "sent", timezone.now(), ""
    except DeliveryError as exc:
        message.status, message.last_error = "failed", str(exc)
    message.save()
    return message


def notify_patient(patient, code, context, channels=("sms",)):
    language = getattr(patient, "preferred_language", "ar") or "ar"
    for channel in channels:
        recipient = patient.email if channel == "email" else patient.mobile
        queue_message(channel, recipient, code, context, language)


def notify_user(user, title, body="", url="", level="info"):
    note = InAppNotification.objects.create(user=user, title=title, body=body, url=url, level=level)
    try:
        from channels.layers import get_channel_layer

        layer = get_channel_layer()
        if layer is not None:
            async_to_sync(layer.group_send)(
                f"user_{user.pk}", {"type": "notify", "title": title, "body": body, "url": url, "level": level}
            )
    except Exception:  # live push is best-effort; the stored notification is the source of truth
        pass
    return note


def notify_users_with_perm(perm, title, body="", url="", level="info", branch=None):
    from django.contrib.auth.models import Permission
    from django.db.models import Q

    from apps.accounts.models import User

    app_label, codename = perm.split(".")
    p = Permission.objects.filter(content_type__app_label=app_label, codename=codename).first()
    if p is None:
        return
    users = User.objects.filter(Q(groups__permissions=p) | Q(user_permissions=p) | Q(is_superuser=True), is_active=True)
    if branch is not None:
        users = users.filter(Q(branch=branch) | Q(all_branches=True) | Q(is_superuser=True))
    for user in users.distinct():
        notify_user(user, title, body, url, level)
