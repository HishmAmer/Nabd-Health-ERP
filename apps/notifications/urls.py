from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "notifications"
urlpatterns = [
    path("inbox/", views.inbox, name="inbox"),
    path("inbox/all/", views.all_notifications, name="all"),
    path("inbox/read-all/", views.mark_all_read, name="mark_all_read"),
    path("inbox/<int:pk>/", views.open_notification, name="open"),
    path("message/<int:pk>/resend/", views.resend, name="resend"),
    *crud_urls(views.MessageCrud, views.MessageTemplateCrud),
]
