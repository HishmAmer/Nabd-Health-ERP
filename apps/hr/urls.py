from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "hr"
urlpatterns = [
    path("", views.home, name="home"),
    *crud_urls(views.EmployeeCrud, views.DepartmentCrud, views.JobTitleCrud),
]
