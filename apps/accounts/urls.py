from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "accounts"
urlpatterns = [
    path("profile/", views.profile, name="profile"),
    *crud_urls(views.UserCrud, views.LoginLogCrud),
]
