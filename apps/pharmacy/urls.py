from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "pharmacy"
urlpatterns = [
    path("", views.home, name="home"),
    path("prescription/<int:pk>/dispense/", views.dispense_rx, name="dispense_rx"),
    path("otc/", views.otc, name="otc"),
    path("otc/search/", views.otc_search, name="otc_search"),
    path("dispense/<int:pk>/return/", views.return_view, name="return"),
    path("dispense/<int:pk>/receipt/", views.receipt_pdf, name="receipt"),
    *crud_urls(views.DispenseCrud, views.ReturnCrud, views.ControlledCrud, views.InteractionCrud),
]
