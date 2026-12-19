from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "emr"
urlpatterns = [
    path("visit/<int:pk>/", views.workspace, name="visit_workspace"),
    path("visit/<int:pk>/save/<str:section>/", views.save_section, name="save_section"),
    path("visit/<int:pk>/icd/", views.icd_search, name="icd_search"),
    path("visit/<int:pk>/dx/", views.add_dx, name="add_dx"),
    path("dx/<int:pk>/remove/", views.remove_dx, name="remove_dx"),
    path("visit/<int:pk>/template/", views.use_template, name="use_template"),
    path("visit/<int:pk>/sign/", views.sign, name="sign"),
    path("visit/<int:pk>/addendum/", views.addendum, name="addendum"),
    path("visit/<int:pk>/refer/", views.refer, name="refer"),
    path("visit/<int:pk>/prescribe/", views.prescribe, name="prescribe"),
    path("visit/<int:pk>/safety/", views.check_safety, name="check_safety"),
    path("visit/<int:pk>/pdf/", views.visit_pdf, name="visit_pdf"),
    path("drugs/", views.drug_search, name="drug_search"),
    path("prescription/<int:pk>/cancel/", views.cancel_rx, name="cancel_rx"),
    path("prescription/<int:pk>/pdf/", views.prescription_pdf, name="prescription_pdf"),
    *crud_urls(views.VisitCrud, views.PrescriptionCrud, views.NoteTemplateCrud, views.ICD10Crud, views.ReferralCrud),
]
