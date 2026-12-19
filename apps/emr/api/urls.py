from rest_framework import serializers
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.core.api.base import ReadOnlyBranchViewSet

from ..models import Diagnosis, ICD10Code, Prescription, PrescriptionItem, Visit
from ..selectors import search_icd10


class DiagnosisSerializer(serializers.ModelSerializer):
    code = serializers.CharField(source="code.code")
    title = serializers.CharField(source="code.title")

    class Meta:
        model = Diagnosis
        fields = ["code", "title", "is_primary"]


class VisitSerializer(serializers.ModelSerializer):
    diagnoses = DiagnosisSerializer(many=True, read_only=True)
    patient_mrn = serializers.CharField(source="patient.mrn", read_only=True)

    class Meta:
        model = Visit
        exclude = ["is_deleted", "deleted_at"]


class VisitViewSet(ReadOnlyBranchViewSet):
    """Visits are read-only over the API: notes, signing and addenda go through the clinical workflow."""

    queryset = Visit.objects.select_related("patient").prefetch_related("diagnoses__code")
    serializer_class = VisitSerializer
    filterset_fields = ["patient", "doctor", "clinic", "status"]
    ordering = ["-started_at"]


class PrescriptionItemSerializer(serializers.ModelSerializer):
    drug = serializers.CharField(source="item.__str__", read_only=True)

    class Meta:
        model = PrescriptionItem
        exclude = ["prescription"]


class PrescriptionSerializer(serializers.ModelSerializer):
    items = PrescriptionItemSerializer(many=True, read_only=True)

    class Meta:
        model = Prescription
        exclude = ["is_deleted", "deleted_at"]


class PrescriptionViewSet(ReadOnlyBranchViewSet):
    queryset = Prescription.objects.prefetch_related("items__item")
    serializer_class = PrescriptionSerializer
    filterset_fields = ["patient", "doctor", "status", "visit"]
    ordering = ["-created_at"]


class ICD10Serializer(serializers.ModelSerializer):
    class Meta:
        model = ICD10Code
        fields = ["code", "title_en", "title_ar"]


class ICD10ViewSet(ReadOnlyModelViewSet):
    queryset = ICD10Code.objects.order_by("code")
    serializer_class = ICD10Serializer
    lookup_field = "code"

    def get_queryset(self):
        q = self.request.query_params.get("q")
        return search_icd10(q) if q else super().get_queryset()


def register(router):
    router.register("visits", VisitViewSet, basename="visit")
    router.register("prescriptions", PrescriptionViewSet, basename="prescription")
    router.register("icd10", ICD10ViewSet, basename="icd10")
