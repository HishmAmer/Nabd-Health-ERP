from apps.core.api.base import make_serializer, make_viewset

from ..models import Asset, AssetCategory, MaintenanceTicket

AssetSerializer = make_serializer(
    Asset,
    read_only=(
        "number",
        "accumulated_depreciation",
        "acquisition_entry",
        "disposal_entry",
        "disposed_on",
        "disposal_proceeds",
        "status",
    ),
)


def register(router):
    router.register(
        "assets/assets",
        make_viewset(
            Asset,
            serializer_class=AssetSerializer,
            read_only=True,
            search=["number", "name_ar", "serial_no"],
            filters=["status", "category"],
            select_related=["category"],
        ),
        basename="asset",
    )
    router.register("assets/categories", make_viewset(AssetCategory, read_only=True), basename="assetcategory")
    router.register(
        "assets/tickets",
        make_viewset(MaintenanceTicket, read_only=True, filters=["status", "kind", "asset"]),
        basename="maintenanceticket",
    )
