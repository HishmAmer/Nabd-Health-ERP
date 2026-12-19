from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "laboratory"
urlpatterns = [
    path("", views.home, name="home"),
    path("worklist/", views.worklist, name="worklist"),
    path("order/new/", views.order_new, name="order_new"),
    path("visit/<int:pk>/orders/", views.visit_orders, name="visit_orders"),
    path("patient/<int:pk>/recent/", views.patient_recent, name="patient_recent"),
    path("laborder/<int:pk>/results/", views.results, name="results"),
    path("laborder/<int:pk>/labels/", views.labels, name="labels"),
    path("laborder/<int:pk>/report/", views.report_pdf, name="report_pdf"),
    path("test/<int:pk>/range/", views.range_create_for, name="range_create_for"),
    path("verify/<str:token>/", views.verify_public, name="verify"),
    *crud_urls(views.LabOrderCrud, views.LabTestCrud, views.ReferenceRangeCrud, views.LabPanelCrud),
    path("laborder/<int:pk>/<str:name>/", views.action, name="action"),
]
