from django.contrib import admin

from .models import PortalLogin


@admin.register(PortalLogin)
class PortalLoginAdmin(admin.ModelAdmin):
    list_display = ("patient", "at", "ip")
    search_fields = ("patient__mrn", "patient__name_ar")
    readonly_fields = ("patient", "at", "ip", "user_agent")

    def has_add_permission(self, request):
        return False
