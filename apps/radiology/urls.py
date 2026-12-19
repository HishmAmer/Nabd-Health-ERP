from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "radiology"
urlpatterns = [
    path("", views.home, name="home"),
    path("worklist/", views.worklist, name="worklist"),
    path("order/new/", views.order_new, name="order_new"),
    path("radorder/<int:pk>/images/", views.upload_image, name="upload_image"),
    path("radorder/<int:pk>/pdf/", views.report_pdf, name="report_pdf"),
    path("image/<int:pk>/", views.image_file, name="image"),
    path("image/<int:pk>/delete/", views.delete_image, name="delete_image"),
    path("verify/<str:token>/", views.verify_public, name="verify"),
    *crud_urls(views.RadOrderCrud, views.RadExamCrud, views.ReportTemplateCrud),
    path("radorder/<int:pk>/<str:name>/", views.action, name="action"),
]
