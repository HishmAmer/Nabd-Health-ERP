from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("dashboard/", views.dashboard, name="dashboard"),
    path("my-day/", views.doctor_dashboard, name="doctor_dashboard"),
    path("", views.index, name="index"),
    path("<slug:code>/", views.report, name="report"),
]
