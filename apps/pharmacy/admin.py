from django.contrib import admin

from .models import ControlledDrugEntry, Dispense, DispenseLine, DrugInteraction, PharmacyReturn, PharmacyReturnLine


@admin.register(DrugInteraction)
class InteractionAdmin(admin.ModelAdmin):
    list_display = ("drug_a", "drug_b", "severity")
    list_filter = ("severity",)
    search_fields = ("drug_a", "drug_b")


class ReadOnlyInline(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Dispense)
class DispenseAdmin(admin.ModelAdmin):
    list_display = ("number", "kind", "patient", "customer_name", "status", "total", "created_at")
    list_filter = ("kind", "status", "branch")
    search_fields = ("number", "patient__mrn", "customer_name")
    raw_id_fields = ("patient", "prescription")
    inlines = [type("LineInline", (ReadOnlyInline,), {"model": DispenseLine})]

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(PharmacyReturn)
class ReturnAdmin(admin.ModelAdmin):
    list_display = ("number", "dispense", "total", "created_at")
    inlines = [type("ReturnLineInline", (ReadOnlyInline,), {"model": PharmacyReturnLine})]

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ControlledDrugEntry)
class ControlledAdmin(admin.ModelAdmin):
    list_display = ("created_at", "item", "kind", "quantity", "balance_after", "reference", "created_by", "witness")
    list_filter = ("kind", "branch")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
