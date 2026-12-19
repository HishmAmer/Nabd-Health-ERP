from django.contrib import admin

from .models import RadExam, RadImage, RadOrder, ReportTemplate


@admin.register(RadExam)
class RadExamAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "modality", "body_part", "price", "is_active")
    list_filter = ("modality", "is_active")
    search_fields = ("code", "name_ar", "name_en")


class ImageInline(admin.TabularInline):
    model = RadImage
    extra = 0


@admin.register(RadOrder)
class RadOrderAdmin(admin.ModelAdmin):
    list_display = ("number", "patient", "exam", "priority", "status", "scheduled_at")
    list_filter = ("status", "priority", "exam__modality", "branch")
    search_fields = ("number", "patient__name_ar", "patient__mrn")
    list_select_related = ("patient", "exam")
    raw_id_fields = ("patient", "visit")
    inlines = [ImageInline]


admin.site.register(ReportTemplate, list_display=("name", "modality", "exam", "is_active"))
