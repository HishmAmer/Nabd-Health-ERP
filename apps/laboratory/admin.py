from django.contrib import admin

from .models import LabOrder, LabOrderItem, LabPanel, LabTest, ReferenceRange


class RangeInline(admin.TabularInline):
    model = ReferenceRange
    extra = 0


@admin.register(LabTest)
class LabTestAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "name_en", "category", "sample_type", "unit", "price", "is_active")
    list_filter = ("category", "sample_type", "is_active")
    search_fields = ("code", "name_ar", "name_en")
    inlines = [RangeInline]


@admin.register(LabPanel)
class LabPanelAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "price", "is_active")
    filter_horizontal = ("tests",)


class ItemInline(admin.TabularInline):
    model = LabOrderItem
    extra = 0
    raw_id_fields = ("test",)


@admin.register(LabOrder)
class LabOrderAdmin(admin.ModelAdmin):
    list_display = ("number", "patient", "doctor", "priority", "status", "created_at")
    list_filter = ("status", "priority", "branch")
    search_fields = ("number", "patient__name_ar", "patient__mrn")
    list_select_related = ("patient", "doctor")
    raw_id_fields = ("patient", "visit")
    inlines = [ItemInline]
