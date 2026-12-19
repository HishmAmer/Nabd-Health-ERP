from django.contrib import admin

from .models import Account, CostCenter, FiscalPeriod, JournalEntry, JournalLine, Voucher


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "type", "system_key", "is_postable", "is_active")
    list_filter = ("type", "is_postable", "is_active")
    search_fields = ("code", "name_ar", "name_en", "system_key")


class LineInline(admin.TabularInline):
    model = JournalLine
    extra = 0

    def has_change_permission(self, request, obj=None):
        return obj is not None and obj.status == "draft"


@admin.register(JournalEntry)
class JournalAdmin(admin.ModelAdmin):
    """Posted entries are corrected by reversal from the accounting screens, never edited."""

    list_display = ("number", "date", "description", "kind", "status", "total", "branch")
    list_filter = ("status", "kind", "branch")
    search_fields = ("number", "description", "reference")
    inlines = [LineInline]

    def has_change_permission(self, request, obj=None):
        return obj is None or obj.status == "draft"

    def has_delete_permission(self, request, obj=None):
        return obj is not None and obj.status == "draft"


admin.site.register(CostCenter, list_display=("code", "name_ar", "branch", "is_active"))
admin.site.register(FiscalPeriod, list_display=("year", "month", "status", "closed_at"))
admin.site.register(Voucher, list_display=("number", "kind", "date", "party", "amount", "status"))
