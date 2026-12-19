from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import LoginLog, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    fieldsets = BaseUserAdmin.fieldsets + (
        ("Nabd", {"fields": ("full_name_ar", "phone", "branch", "all_branches", "avatar")}),
    )
    list_display = ("username", "full_name_ar", "branch", "is_active", "last_login")
    list_filter = ("branch", "is_active", "groups")
    search_fields = ("username", "full_name_ar", "first_name", "last_name", "phone")


@admin.register(LoginLog)
class LoginLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "username", "event", "ip_address")
    list_filter = ("event",)
    search_fields = ("username", "ip_address")
