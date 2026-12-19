from django.contrib import admin

from .models import Allergy, Patient, PatientAttachment


class AllergyInline(admin.TabularInline):
    model = Allergy
    extra = 0


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ("mrn", "name_ar", "mobile", "national_id", "gender", "date_of_birth")
    search_fields = ("mrn", "name_ar", "name_en", "mobile", "national_id")
    list_filter = ("gender", "blood_type")
    inlines = [AllergyInline]


admin.site.register(PatientAttachment, list_display=("title", "patient", "category", "created_at"))
