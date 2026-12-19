from django.core.exceptions import ValidationError
from rest_framework import serializers
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api.base import ReadOnlyBranchViewSet, make_viewset
from apps.patients.models import Patient

from .. import services
from ..models import RadExam, RadOrder


class RadOrderSerializer(serializers.ModelSerializer):
    exam_name = serializers.CharField(source="exam.name", read_only=True)

    class Meta:
        model = RadOrder
        exclude = ["is_deleted", "deleted_at"]


class RadOrderCreateSerializer(serializers.Serializer):
    patient = serializers.PrimaryKeyRelatedField(queryset=Patient.objects.all())
    exams = serializers.PrimaryKeyRelatedField(queryset=RadExam.objects.filter(is_active=True), many=True)
    priority = serializers.ChoiceField(choices=RadOrder.PRIORITY, default="routine")
    clinical_info = serializers.CharField(required=False, allow_blank=True, default="")


class RadOrderViewSet(ReadOnlyBranchViewSet):
    http_method_names = ["get", "post", "head", "options"]
    queryset = RadOrder.objects.select_related("patient", "exam")
    serializer_class = RadOrderSerializer
    filterset_fields = ["patient", "status", "priority", "visit", "exam__modality"]
    search_fields = ["number", "patient__mrn"]
    ordering = ["-created_at"]

    def create(self, request, *args, **kwargs):
        ser = RadOrderCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            orders = services.create_rad_orders(
                patient=d["patient"],
                user=request.user,
                exams=d["exams"],
                priority=d["priority"],
                clinical_info=d["clinical_info"],
            )
        except ValidationError as exc:
            raise DRFValidationError(exc.messages) from exc
        return Response(RadOrderSerializer(orders, many=True).data, status=201)


def register(router):
    router.register("rad-orders", RadOrderViewSet, basename="radorder")
    router.register(
        "rad-exams",
        make_viewset(RadExam, search=["code", "name_ar", "name_en"], filters=["modality", "is_active"]),
        basename="radexam",
    )
