from django.urls import path

from apps.appointments.consumers import QueueConsumer
from apps.notifications.consumers import UserNotificationConsumer

websocket_urlpatterns = [
    path("ws/queue/<int:branch_id>/", QueueConsumer.as_asgi()),
    path("ws/notifications/", UserNotificationConsumer.as_asgi()),
]
