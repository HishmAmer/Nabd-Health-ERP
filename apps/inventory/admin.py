from django.contrib import admin

from . import models as m


@admin.register(m.Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = (
        "sku",
        "name_ar",
        "kind",
        "is_drug",
        "is_controlled",
        "otc_allowed",
        "sale_price",
        "avg_cost",
        "is_active",
    )
    list_filter = ("kind", "is_drug", "is_controlled", "otc_allowed", "is_active", "category")
    search_fields = ("sku", "barcode", "name_ar", "name_en", "generic_name")
    readonly_fields = ("avg_cost",)


@admin.register(m.StockBatch)
class BatchAdmin(admin.ModelAdmin):
    list_display = ("item", "warehouse", "batch_no", "expiry_date", "quantity", "unit_cost")
    list_filter = ("warehouse",)
    search_fields = ("item__name_ar", "item__sku", "batch_no")
    list_select_related = ("item", "warehouse")

    def has_change_permission(self, request, obj=None):
        return False  # stock changes only through posted documents


@admin.register(m.StockMove)
class MoveAdmin(admin.ModelAdmin):
    list_display = ("created_at", "item", "warehouse", "kind", "quantity", "unit_cost", "reference")
    list_filter = ("kind", "branch", "warehouse")
    search_fields = ("item__name_ar", "reference")
    list_select_related = ("item", "warehouse")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


def _lines(model):
    return type(f"{model.__name__}Inline", (admin.TabularInline,), {"model": model, "extra": 0})


@admin.register(m.PurchaseRequest)
class PRAdmin(admin.ModelAdmin):
    list_display = ("number", "branch", "status", "created_at")
    list_filter = ("status", "branch")
    inlines = [_lines(m.PurchaseRequestLine)]


@admin.register(m.PurchaseOrder)
class POAdmin(admin.ModelAdmin):
    list_display = ("number", "supplier", "branch", "status", "total")
    list_filter = ("status", "branch")
    search_fields = ("number", "supplier__name")
    inlines = [_lines(m.PurchaseOrderLine)]


@admin.register(m.GoodsReceipt)
class GRNAdmin(admin.ModelAdmin):
    list_display = ("number", "order", "branch", "status")
    list_filter = ("status", "branch")
    inlines = [_lines(m.GoodsReceiptLine)]


@admin.register(m.StockTransfer)
class TransferAdmin(admin.ModelAdmin):
    list_display = ("number", "source", "destination", "status")
    inlines = [_lines(m.StockTransferLine)]


@admin.register(m.StockCount)
class CountAdmin(admin.ModelAdmin):
    list_display = ("number", "warehouse", "status")
    inlines = [_lines(m.StockCountLine)]


admin.site.register(m.UnitOfMeasure, list_display=("name_ar", "name_en", "code"))
admin.site.register(m.ItemCategory, list_display=("name_ar", "name_en"))
admin.site.register(m.Warehouse, list_display=("code", "name_ar", "branch", "kind", "is_active"))
admin.site.register(
    m.Supplier, list_display=("code", "name", "vat_number", "phone", "is_active"), search_fields=("name",)
)
admin.site.register(m.SupplierInvoice, list_display=("number", "supplier", "status", "total", "paid_amount"))
admin.site.register(m.SupplierPayment, list_display=("number", "supplier", "amount", "payment_date"))
