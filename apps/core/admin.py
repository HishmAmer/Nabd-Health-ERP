from django.contrib import admin

from .models import Branch, Clinic, ClinicSettings, ImportJob, NumberSequence, Specialty


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "name_en", "is_active")
    search_fields = ("code", "name_ar", "name_en")


@admin.register(Clinic)
class ClinicAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "branch", "specialty", "is_active")
    list_filter = ("branch", "specialty")
    search_fields = ("code", "name_ar", "name_en")


admin.site.register(Specialty)
admin.site.register(ClinicSettings)
admin.site.register(NumberSequence, list_display=("doc_type", "prefix", "pattern", "last_value"))
admin.site.register(ImportJob, list_display=("kind", "status", "created_count", "created_at"))
admin.site.site_header = "Nabd Health ERP"
