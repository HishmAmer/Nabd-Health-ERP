from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "patients"
urlpatterns = [
    path("lookup/", views.patient_lookup, name="lookup"),
    path("patient/<int:pk>/tab/<str:tab>/", views.patient_tab, name="tab"),
    path("patient/<int:pk>/allergies/", views.add_allergy, name="add_allergy"),
    path("allergy/<int:pk>/remove/", views.remove_allergy, name="remove_allergy"),
    path("patient/<int:pk>/attachments/", views.upload_attachment, name="upload_attachment"),
    path("attachment/<int:pk>/delete/", views.delete_attachment, name="delete_attachment"),
    path("patient/<int:pk>/merge/", views.merge, name="merge"),
    path("patient/<int:pk>/card/", views.patient_card, name="card"),
    *crud_urls(views.PatientCrud),
]
