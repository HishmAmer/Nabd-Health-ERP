from apps.core.api.base import make_viewset

from ..models import Message, MessageTemplate


def register(router):
    router.register(
        "notifications/messages",
        make_viewset(Message, read_only=True, search=["recipient"], filters=["channel", "status"]),
        basename="message",
    )
    router.register(
        "notifications/templates", make_viewset(MessageTemplate, filters=["channel"]), basename="messagetemplate"
    )
