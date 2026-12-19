from django.urls import path
from django.views.generic import RedirectView

from apps.core.crud import crud_urls

from . import views

app_name = "billing"
urlpatterns = [
    path("", RedirectView.as_view(pattern_name="billing:invoice_list"), name="home"),
    path("cashier/", views.cashier, name="cashier"),
    path("cashier/open/", views.shift_open, name="shift_open"),
    path("shift/<int:pk>/close/", views.shift_close, name="shift_close"),
    path("patient/<int:pk>/invoice/", views.invoice_from_patient, name="invoice_from_patient"),
    path("invoice/<int:pk>/pay/", views.invoice_pay, name="invoice_pay"),
    path("invoice/<int:pk>/pdf/", views.invoice_pdf, name="invoice_pdf"),
    path("payment/<int:pk>/receipt/", views.receipt_pdf, name="receipt_pdf"),
    path("refund/<int:pk>/approve/", views.refund_approve, name="refund_approve"),
    path("refund/<int:pk>/reject/", views.refund_reject, name="refund_reject"),
    path("refund/<int:pk>/pay/", views.refund_pay, name="refund_pay"),
    path("preauth/<int:pk>/decide/", views.preauth_decide, name="preauth_decide"),
    path("claim/build/", views.claim_build, name="claim_build"),
    path("claim/<int:pk>/export/", views.claim_export, name="claim_export"),
    *crud_urls(
        views.InvoiceCrud,
        views.ShiftCrud,
        views.PaymentCrud,
        views.RefundCrud,
        views.ServiceItemCrud,
        views.PriceListCrud,
        views.CompanyCrud,
        views.PlanCrud,
        views.PolicyCrud,
        views.PreAuthCrud,
        views.ClaimCrud,
    ),
    path("invoice/<int:pk>/<str:name>/", views.invoice_action, name="invoice_action"),
    path("claim/<int:pk>/<str:name>/", views.claim_action, name="claim_action"),
]
