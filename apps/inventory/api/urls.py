from rest_framework import serializers

from apps.core.api.base import ReadOnlyBranchViewSet, make_viewset
from apps.core.branching import resolve_branch

from .. import selectors
from ..models import Item, PurchaseOrder, StockBatch, Supplier, Warehouse


class StockLevelSerializer(serializers.ModelSerializer):
    on_hand = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    stock_value = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    unit = serializers.CharField(source="unit.name", read_only=True)

    class Meta:
        model = Item
        fields = [
            "id",
            "sku",
            "barcode",
            "name_ar",
            "name_en",
            "unit",
            "reorder_level",
            "avg_cost",
            "on_hand",
            "stock_value",
        ]


class StockLevelViewSet(ReadOnlyBranchViewSet):
    """On-hand quantity per item in the caller's branch."""

    serializer_class = StockLevelSerializer
    queryset = Item.objects.none()
    search_fields = ["sku", "barcode", "name_ar", "name_en", "generic_name"]
    filterset_fields = ["category", "is_drug"]
    ordering = ["name_ar"]

    def get_queryset(self):
        branch = resolve_branch(self.request.user, getattr(self.request, "session", None))
        return selectors.stock_levels(branch)


class BatchViewSet(ReadOnlyBranchViewSet):
    queryset = StockBatch.objects.filter(quantity__gt=0).select_related("item", "warehouse")
    serializer_class = type(
        "BatchSerializer",
        (serializers.ModelSerializer,),
        {"Meta": type("Meta", (), {"model": StockBatch, "fields": "__all__"})},
    )
    filterset_fields = ["item", "warehouse"]
    search_fields = ["batch_no", "item__name_ar", "item__sku"]
    ordering = ["expiry_date"]

    def get_queryset(self):
        qs = super().get_queryset()
        branch = resolve_branch(self.request.user, getattr(self.request, "session", None))
        return qs.filter(warehouse__branch=branch) if branch else qs


def register(router):
    router.register(
        "items",
        make_viewset(
            Item,
            search=["sku", "barcode", "name_ar", "name_en", "generic_name"],
            filters=["category", "kind", "is_drug", "is_controlled", "otc_allowed", "is_active"],
            read_only=True,
            select_related=["unit", "category"],
        ),
        basename="item",
    )
    router.register("stock", StockLevelViewSet, basename="stock")
    router.register("batches", BatchViewSet, basename="batch")
    router.register(
        "warehouses", make_viewset(Warehouse, filters=["kind", "is_active"], read_only=True), basename="warehouse"
    )
    router.register(
        "suppliers", make_viewset(Supplier, search=["code", "name", "vat_number"], read_only=True), basename="supplier"
    )
    router.register(
        "purchase-orders",
        make_viewset(
            PurchaseOrder,
            search=["number", "supplier__name"],
            filters=["status", "supplier"],
            read_only=True,
            select_related=["supplier"],
        ),
        basename="purchaseorder",
    )
