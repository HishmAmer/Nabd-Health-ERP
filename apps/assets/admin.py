from django.contrib import admin

from .models import Asset, AssetCategory, DepreciationEntry, MaintenanceTicket


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = ("number", "name_ar", "category", "branch", "cost", "accumulated_depreciation", "status")
    list_filter = ("status", "category", "branch")
    search_fields = ("number", "name_ar", "serial_no")
    readonly_fields = ("accumulated_depreciation", "acquisition_entry", "disposal_entry")


@admin.register(MaintenanceTicket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ("number", "asset", "kind", "priority", "status", "cost")
    list_filter = ("status", "kind", "priority")
    search_fields = ("number", "asset__name_ar")


@admin.register(DepreciationEntry)
class DepreciationAdmin(admin.ModelAdmin):
    """Depreciation changes only through the monthly run, which keeps the journal in step."""

    list_display = ("asset", "year", "month", "amount", "entry")
    list_filter = ("year", "month")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(AssetCategory)
