from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "inventory"
urlpatterns = [
    path("", views.home, name="home"),
    path("stock/", views.stock, name="stock"),
    path("expiry/", views.expiry, name="expiry"),
    path("supplier/<int:pk>/statement/", views.supplier_statement, name="supplier_statement"),
    path("purchaseorder/<int:pk>/receive/", views.receive, name="receive"),
    path("purchaseorder/<int:pk>/pdf/", views.order_pdf, name="order_pdf"),
    path("receipt/<int:pk>/invoice/", views.invoice_receipt, name="invoice_receipt"),
    path("transfer/<int:pk>/post/", views.transfer_post, name="transfer_post"),
    path("count/<int:pk>/save/", views.count_save, name="count_save"),
    *crud_urls(
        views.ItemCrud,
        views.CategoryCrud,
        views.UnitCrud,
        views.WarehouseCrud,
        views.SupplierCrud,
        views.BatchCrud,
        views.MoveCrud,
        views.PurchaseRequestCrud,
        views.PurchaseOrderCrud,
        views.GoodsReceiptCrud,
        views.SupplierInvoiceCrud,
        views.SupplierPaymentCrud,
        views.TransferCrud,
        views.CountCrud,
    ),
    path("purchaserequest/<int:pk>/<str:name>/", views.request_action, name="request_action"),
    path("purchaseorder/<int:pk>/<str:name>/", views.order_action, name="order_action"),
    path("supplierinvoice/<int:pk>/<str:name>/", views.invoice_action, name="invoice_action"),
]
