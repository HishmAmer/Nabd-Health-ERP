from django.contrib import admin

from .models import Department, Employee, JobTitle


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("number", "name_ar", "kind", "department", "status", "license_expiry")
    list_filter = ("kind", "status", "branch")
    search_fields = ("number", "name_ar", "name_en")


admin.site.register(Department)
admin.site.register(JobTitle)
