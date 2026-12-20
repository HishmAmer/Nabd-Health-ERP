from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "assets"
urlpatterns = [
    path("", views.home, name="home"),
    path("register/", views.register, name="register"),
    path("asset/<int:pk>/capitalize/", views.asset_capitalize, name="asset_capitalize"),
    path("asset/<int:pk>/dispose/", views.asset_dispose, name="asset_dispose"),
    path("asset/<int:pk>/label/", views.asset_label, name="asset_label"),
    path("ticket/<int:pk>/do/<str:action>/", views.ticket_action, name="ticket_action"),
    path("depreciation/run/", views.depreciation_run, name="depreciation_run"),
    *crud_urls(views.AssetCrud, views.CategoryCrud, views.TicketCrud, views.DepreciationCrud),
]
