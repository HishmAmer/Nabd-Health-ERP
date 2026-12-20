import pytest
from django.urls import reverse

from apps.notifications import services
from apps.notifications.backends import DeliveryError
from apps.notifications.models import InAppNotification, Message, MessageTemplate
from apps.notifications.tasks import retry_failed

pytestmark = pytest.mark.django_db
CTX = {"number": "APT-1", "doctor": "Dr X", "clinic": "C1", "date": "2026-12-24", "time": "10:30"}


class FailingBackend:
    def send(self, message):
        raise DeliveryError("gateway down")


@pytest.fixture
def failing_sms(settings):
    settings.NOTIFICATION_BACKENDS = {**settings.NOTIFICATION_BACKENDS, "sms": f"{__name__}.FailingBackend"}


def test_default_template_is_used_and_language_respected():
    _, ar = services.render_template("appointment_booked", "sms", CTX, "ar")
    _, en = services.render_template("appointment_booked", "sms", CTX, "en")
    assert "APT-1" in ar and "APT-1" in en and ar != en


def test_custom_template_overrides_default_and_falls_back_when_broken():
    tpl = MessageTemplate.objects.create(code="appointment_booked", channel="sms", body_ar="حجز {{ number }}")
    assert services.render_template("appointment_booked", "sms", CTX)[1] == "حجز APT-1"
    # English falls back to the Arabic text when no English body is set.
    assert services.render_template("appointment_booked", "sms", CTX, "en")[1] == "حجز APT-1"
    MessageTemplate.objects.filter(pk=tpl.pk).update(body_ar="{% if %}")
    assert "APT-1" in services.render_template("appointment_booked", "sms", CTX)[1]


def test_queue_and_deliver(django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        msg = services.queue_message("sms", "0500000000", "appointment_booked", CTX)
    msg.refresh_from_db()
    assert msg.status == "sent" and msg.attempts == 1 and msg.sent_at
    assert services.queue_message("sms", "", "appointment_booked", CTX) is None


def test_failure_is_recorded_and_retried_until_max(failing_sms, django_capture_on_commit_callbacks, settings):
    with django_capture_on_commit_callbacks(execute=True):
        msg = services.queue_message("sms", "0500000000", "appointment_booked", CTX)
    msg.refresh_from_db()
    assert msg.status == "failed" and msg.last_error == "gateway down"
    for _ in range(10):
        retry_failed()
    msg.refresh_from_db()
    assert msg.attempts == services.MAX_ATTEMPTS

    settings.NOTIFICATION_BACKENDS = {
        **settings.NOTIFICATION_BACKENDS,
        "sms": "apps.notifications.backends.ConsoleSMSBackend",
    }
    retry_failed()
    msg.refresh_from_db()
    assert msg.status == "failed", "messages past the attempt limit are left for a manual resend"


def test_sent_message_is_not_sent_twice():
    msg = Message.objects.create(channel="sms", recipient="1", body="x", status="sent", attempts=1)
    services.deliver(msg)
    assert msg.attempts == 1


def test_notify_users_with_perm_filters_by_branch(make_user, branch, other_branch):
    here = make_user("lab_tech")
    there = make_user("lab_tech", branch_obj=other_branch)
    everywhere = make_user("lab_tech", branch_obj=other_branch, all_branches=True)
    nurse = make_user("reception")
    services.notify_users_with_perm("laboratory.view_laborder", "Critical", branch=branch)
    got = set(InAppNotification.objects.values_list("user_id", flat=True))
    assert here.pk in got and everywhere.pk in got
    assert there.pk not in got and nurse.pk not in got


def test_inbox_open_and_mark_all_read(client_for):
    c = client_for("reception")
    local = services.notify_user(c.user, "Local", url="/patients/")
    outside = services.notify_user(c.user, "Outside", url="https://evil.example/")
    other = services.notify_user(client_for("reception").user, "Not mine")

    assert "Local" in c.get(reverse("notifications:inbox")).content.decode()
    assert c.get(reverse("notifications:open", args=[local.pk])).url == "/patients/"
    assert c.get(reverse("notifications:open", args=[outside.pk])).url == reverse("notifications:all")
    assert c.get(reverse("notifications:open", args=[other.pk])).status_code == 404
    local.refresh_from_db()
    assert local.read_at

    page = c.get(reverse("notifications:all")).content.decode()
    assert "Outside" in page and "Not mine" not in page
    c.post(reverse("notifications:mark_all_read"))
    assert not c.user.in_app_notifications.filter(read_at__isnull=True).exists()


def test_template_form_rejects_bad_syntax_and_blocked_tags(admin_client):
    url = reverse("notifications:messagetemplate_create")
    data = {"code": "custom", "channel": "sms", "body_ar": "{% if %}", "is_active": "on"}
    assert admin_client.post(url, data).status_code == 200
    data["body_ar"] = "{% load static %}hi"
    assert admin_client.post(url, data).status_code == 200
    assert not MessageTemplate.objects.exists()
    data["body_ar"] = "موعدك {{ number }} مع {{ doctor }}"
    assert admin_client.post(url, data).status_code == 302
    tpl = MessageTemplate.objects.get()
    page = admin_client.get(reverse("notifications:messagetemplate_detail", args=[tpl.pk])).content.decode()
    assert "APT-2026-000123" in page


def test_resend_needs_permission(client_for, admin_client):
    msg = Message.objects.create(channel="sms", recipient="1", body="x", status="failed", attempts=1)
    url = reverse("notifications:resend", args=[msg.pk])
    assert client_for("reception").post(url).status_code == 403
    admin_client.post(url)
    msg.refresh_from_db()
    assert msg.status == "sent"
