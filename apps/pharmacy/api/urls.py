from django.core.exceptions import ValidationError
from rest_framework import serializers
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api.base import ReadOnlyBranchViewSet, make_viewset
from apps.core.branching import default_branch
from apps.inventory.models import Item
from apps.patients.models import Patient

from .. import services
from ..models import Dispense, DispenseLine, DrugInteraction


class DispenseLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source="item.name", read_only=True)

    class Meta:
        model = DispenseLine
        fields = ["id", "item", "item_name", "batch", "quantity", "unit_price", "vat_rate", "returned_quantity"]


class DispenseSerializer(serializers.ModelSerializer):
    lines = DispenseLineSerializer(many=True, read_only=True)

    class Meta:
        model = Dispense
        exclude = ["is_deleted", "deleted_at"]


class OTCLineSerializer(serializers.Serializer):
    item = serializers.PrimaryKeyRelatedField(queryset=Item.objects.filter(is_active=True))
    quantity = serializers.DecimalField(max_digits=10, decimal_places=3, min_value=0)


class OTCSaleSerializer(serializers.Serializer):
    lines = OTCLineSerializer(many=True)
    patient = serializers.PrimaryKeyRelatedField(queryset=Patient.objects.all(), required=False, allow_null=True)
    customer_name = serializers.CharField(required=False, allow_blank=True, default="")


class DispenseViewSet(ReadOnlyBranchViewSet):
    """Read dispenses; POST records an over-the-counter sale through the pharmacy service."""

    http_method_names = ["get", "post", "head", "options"]
    queryset = Dispense.objects.select_related("patient", "prescription").prefetch_related("lines__item")
    serializer_class = DispenseSerializer
    filterset_fields = ["kind", "status", "patient", "prescription"]
    search_fields = ["number", "patient__mrn", "customer_name"]
    ordering = ["-created_at"]

    def create(self, request, *args, **kwargs):
        if not request.user.has_perm("pharmacy.add_dispense"):
            self.permission_denied(request)
        ser = OTCSaleSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            dispense = services.sell_otc(
                request.user,
                [(x["item"], x["quantity"]) for x in d["lines"]],
                branch=default_branch(request),
                patient=d.get("patient"),
                customer_name=d["customer_name"],
            )
        except ValidationError as exc:
            raise DRFValidationError(exc.messages) from exc
        return Response(DispenseSerializer(dispense).data, status=201)


def register(router):
    router.register("dispenses", DispenseViewSet, basename="dispense")
    router.register(
        "drug-interactions",
        make_viewset(DrugInteraction, filters=["severity"], read_only=True, select_related=["drug_a", "drug_b"]),
        basename="druginteraction",
    )
