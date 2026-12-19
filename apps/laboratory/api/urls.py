from django.core.exceptions import ValidationError
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api.base import ReadOnlyBranchViewSet, make_viewset
from apps.patients.models import Patient

from .. import services
from ..models import LabOrder, LabOrderItem, LabPanel, LabTest


class LabOrderItemSerializer(serializers.ModelSerializer):
    code = serializers.CharField(source="test.code", read_only=True)
    name = serializers.CharField(source="test.name", read_only=True)

    class Meta:
        model = LabOrderItem
        fields = ["id", "code", "name", "status", "value", "numeric_value", "unit", "reference", "flag", "comment"]


class LabOrderSerializer(serializers.ModelSerializer):
    items = LabOrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = LabOrder
        exclude = ["is_deleted", "deleted_at"]


class LabOrderCreateSerializer(serializers.Serializer):
    patient = serializers.PrimaryKeyRelatedField(queryset=Patient.objects.all())
    tests = serializers.PrimaryKeyRelatedField(
        queryset=LabTest.objects.filter(is_active=True), many=True, required=False
    )
    panels = serializers.PrimaryKeyRelatedField(
        queryset=LabPanel.objects.filter(is_active=True), many=True, required=False
    )
    priority = serializers.ChoiceField(choices=LabOrder.PRIORITY, default="routine")
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class LabOrderViewSet(ReadOnlyBranchViewSet):
    """Orders are created through ``POST /lab-orders/create/`` so panels expand and charges are raised."""

    http_method_names = ["get", "post", "head", "options"]
    queryset = LabOrder.objects.select_related("patient").prefetch_related("items__test")
    serializer_class = LabOrderSerializer
    filterset_fields = ["patient", "status", "priority", "visit"]
    search_fields = ["number", "patient__mrn"]
    ordering = ["-created_at"]

    def create(self, request, *args, **kwargs):
        return self.create_order(request)

    @action(detail=False, methods=["post"], url_path="create")
    def create_order(self, request):
        ser = LabOrderCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            order = services.create_lab_order(
                patient=d["patient"],
                user=request.user,
                tests=d.get("tests", []),
                panels=d.get("panels", []),
                priority=d["priority"],
                notes=d["notes"],
            )
        except ValidationError as exc:
            raise DRFValidationError(getattr(exc, "messages", [str(exc)])) from exc
        return Response(LabOrderSerializer(order).data, status=201)


def register(router):
    router.register("lab-orders", LabOrderViewSet, basename="laborder")
    router.register(
        "lab-tests",
        make_viewset(LabTest, search=["code", "name_ar", "name_en"], filters=["category", "is_active"]),
        basename="labtest",
    )
    router.register("lab-panels", make_viewset(LabPanel, read_only=True), basename="labpanel")
