from django.contrib import admin

from .models import InAppNotification, Message, MessageTemplate


@admin.register(MessageTemplate)
class MessageTemplateAdmin(admin.ModelAdmin):
    list_display = ("code", "channel", "is_active")
    list_filter = ("channel", "is_active")


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ("created_at", "channel", "recipient", "status", "attempts")
    list_filter = ("channel", "status")
    search_fields = ("recipient",)


admin.site.register(InAppNotification, list_display=("created_at", "user", "title", "read_at"))
