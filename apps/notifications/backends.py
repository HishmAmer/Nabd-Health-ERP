"""Delivery channels. Each backend raises ``DeliveryError`` on failure so the task layer can retry."""

import json
import logging
import urllib.request

from django.conf import settings
from django.core.mail import send_mail

log = logging.getLogger(__name__)


class DeliveryError(Exception):
    pass


class BaseBackend:
    def send(self, message):
        raise NotImplementedError


class ConsoleSMSBackend(BaseBackend):
    """Default until an SMS provider is chosen (see README, open decisions)."""

    def send(self, message):
        log.info("SMS to %s: %s", message.recipient, message.body)
        return "console"


class HttpSMSBackend(BaseBackend):
    """Generic JSON-over-HTTPS SMS gateway: POST {to, from, text} with a bearer token."""

    def send(self, message):
        if not settings.SMS_HTTP_URL:
            raise DeliveryError("SMS_HTTP_URL is not configured")
        payload = json.dumps({"to": message.recipient, "from": settings.SMS_SENDER, "text": message.body}).encode()
        req = urllib.request.Request(
            settings.SMS_HTTP_URL,
            data=payload,
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {settings.SMS_HTTP_TOKEN}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode()[:120]
        except Exception as exc:  # network and HTTP errors alike are retried
            raise DeliveryError(str(exc)) from exc


class WhatsAppCloudBackend(BaseBackend):
    def send(self, message):
        if not (settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID):
            log.info("WhatsApp (not configured) to %s: %s", message.recipient, message.body)
            return "console"
        url = (
            f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/"
            f"{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
        )
        payload = json.dumps(
            {
                "messaging_product": "whatsapp",
                "to": message.recipient.lstrip("+"),
                "type": "text",
                "text": {"body": message.body},
            }
        ).encode()
        req = urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {settings.WHATSAPP_TOKEN}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
                return (data.get("messages") or [{}])[0].get("id", "")
        except Exception as exc:
            raise DeliveryError(str(exc)) from exc


class EmailBackend(BaseBackend):
    def send(self, message):
        try:
            send_mail(message.subject or "Nabd", message.body, settings.DEFAULT_FROM_EMAIL, [message.recipient])
        except Exception as exc:
            raise DeliveryError(str(exc)) from exc
        return "email"


class InAppBackend(BaseBackend):
    def send(self, message):
        from .services import notify_user

        if message.user is None:
            raise DeliveryError("in-app message without user")
        notify_user(message.user, message.subject or message.body[:80], message.body)
        return "in_app"
