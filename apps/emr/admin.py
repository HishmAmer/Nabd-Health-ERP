from django.contrib import admin

from .models import Addendum, Diagnosis, ICD10Code, NoteTemplate, Prescription, PrescriptionItem, Referral, Visit


class DiagnosisInline(admin.TabularInline):
    model = Diagnosis
    extra = 0
    autocomplete_fields = ["code"]


class AddendumInline(admin.StackedInline):
    model = Addendum
    extra = 0
    readonly_fields = ["author", "created_at"]


@admin.register(Visit)
class VisitAdmin(admin.ModelAdmin):
    list_display = ("number", "patient", "doctor", "clinic", "status", "started_at")
    list_filter = ("status", "branch", "clinic")
    search_fields = ("number", "patient__name_ar", "patient__mrn")
    list_select_related = ("patient", "doctor", "clinic")
    raw_id_fields = ("patient", "appointment")
    inlines = [DiagnosisInline, AddendumInline]


class PrescriptionItemInline(admin.TabularInline):
    model = PrescriptionItem
    extra = 0
    raw_id_fields = ["item"]


@admin.register(Prescription)
class PrescriptionAdmin(admin.ModelAdmin):
    list_display = ("number", "patient", "doctor", "status", "created_at")
    list_filter = ("status", "branch")
    search_fields = ("number", "patient__name_ar", "patient__mrn")
    list_select_related = ("patient", "doctor")
    raw_id_fields = ("patient", "visit")
    inlines = [PrescriptionItemInline]


@admin.register(ICD10Code)
class ICD10Admin(admin.ModelAdmin):
    list_display = ("code", "title_en", "title_ar", "chapter")
    search_fields = ("code", "title_en", "title_ar")


admin.site.register(NoteTemplate, list_display=("name", "specialty", "is_active"))
admin.site.register(Referral, list_display=("visit", "to_clinic", "to_doctor", "urgency", "created_at"))
