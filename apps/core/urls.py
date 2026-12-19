from django.urls import path

from . import views
from .crud import crud_urls

app_name = "core"
urlpatterns = [
    path("", views.home, name="home"),
    path("search/", views.global_search, name="search"),
    path("branch/", views.set_branch, name="set_branch"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/import/", views.import_view, name="import"),
    path("settings/import/template/<str:kind>/", views.import_template, name="import_template"),
    *list(crud_urls(views.BranchCrud, views.SpecialtyCrud, views.ClinicCrud, views.NumberSequenceCrud)),
]
_audit = views.AuditCrud()
urlpatterns += [p for p in _audit.urls() if p.name in {"audit_list", "audit_detail"}]
