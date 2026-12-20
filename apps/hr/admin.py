from django.contrib import admin

from .models import (
    Attendance,
    Commission,
    CommissionRule,
    Department,
    Employee,
    Holiday,
    JobTitle,
    LeaveRequest,
    LeaveType,
    PayrollRun,
    Payslip,
    Shift,
    ShiftAssignment,
)


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("number", "name_ar", "kind", "department", "status", "license_expiry")
    list_filter = ("kind", "status", "branch")
    search_fields = ("number", "name_ar", "name_en")


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ("date", "employee", "check_in", "check_out", "status", "late_minutes", "source")
    list_filter = ("status", "source")
    search_fields = ("employee__name_ar", "employee__number")
    date_hierarchy = "date"


@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    list_display = ("number", "employee", "leave_type", "start_date", "end_date", "days", "status")
    list_filter = ("status", "leave_type")
    search_fields = ("number", "employee__name_ar")


class PayslipInline(admin.TabularInline):
    model = Payslip
    extra = 0
    can_delete = False
    fields = ("employee", "worked_days", "gross", "deductions", "net")
    readonly_fields = fields


@admin.register(PayrollRun)
class PayrollRunAdmin(admin.ModelAdmin):
    """Payroll changes go through the app so the journal stays in step; the admin only reads."""

    list_display = ("number", "branch", "year", "month", "net", "status")
    list_filter = ("status", "branch", "year")
    inlines = [PayslipInline]

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Commission)
class CommissionAdmin(admin.ModelAdmin):
    list_display = ("date", "doctor", "invoice", "base", "percent", "amount", "payslip")
    list_filter = ("is_reversal",)

    def has_change_permission(self, request, obj=None):
        return False


for model in (Department, JobTitle, Shift, ShiftAssignment, Holiday, LeaveType, CommissionRule):
    admin.site.register(model)
