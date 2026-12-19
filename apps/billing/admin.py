from django.contrib import admin

from . import models as m


class ReadOnlyMixin:
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ChargeInline(ReadOnlyMixin, admin.TabularInline):
    model = m.ChargeItem
    fields = ("description", "quantity", "unit_price", "discount", "vat_amount", "patient_amount", "insurer_amount")
    extra = 0


@admin.register(m.Invoice)
class InvoiceAdmin(ReadOnlyMixin, admin.ModelAdmin):
    """Money records change only through the billing screens, which keep the audit trail and totals right."""

    list_display = ("number", "patient", "kind", "status", "total", "patient_share", "insurer_share", "paid_amount")
    list_filter = ("status", "kind", "branch")
    search_fields = ("number", "patient__mrn", "patient__name_ar")
    list_select_related = ("patient",)
    inlines = [ChargeInline]


@admin.register(m.Payment)
class PaymentAdmin(ReadOnlyMixin, admin.ModelAdmin):
    list_display = ("number", "invoice", "method", "amount", "created_at")
    list_filter = ("method", "branch")


@admin.register(m.ServiceItem)
class ServiceItemAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "category", "price", "vat_applicable", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("code", "name_ar", "name_en")


class PriceInline(admin.TabularInline):
    model = m.ServicePriceItem
    extra = 0


@admin.register(m.PriceList)
class PriceListAdmin(admin.ModelAdmin):
    list_display = ("name_ar", "is_default", "is_active")
    inlines = [PriceInline]


admin.site.register(m.InsuranceCompany, list_display=("code", "name_ar", "payer_id", "is_active"))
admin.site.register(m.InsurancePlan, list_display=("name", "company", "coinsurance_percent", "annual_limit"))
admin.site.register(
    m.PatientInsurance, list_display=("patient", "plan", "member_no", "valid_to"), raw_id_fields=("patient",)
)
admin.site.register(
    m.PreAuthorization,
    list_display=("number", "patient", "status", "approved_amount"),
    raw_id_fields=("patient", "visit"),
)
admin.site.register(m.CashierShift, list_display=("number", "cashier", "status", "opened_at", "difference"))
admin.site.register(m.Refund, list_display=("number", "invoice", "amount", "status"))
admin.site.register(m.Claim, list_display=("number", "company", "status", "claimed_amount", "paid_amount"))
