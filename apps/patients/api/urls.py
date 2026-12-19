from rest_framework import serializers

from apps.core.api.base import BranchScopedViewSet, make_viewset

from ..models import Allergy, Patient
from ..selectors import search_patients


class PatientAllergySerializer(serializers.ModelSerializer):
    class Meta:
        model = Allergy
        fields = ["id", "kind", "allergen", "reaction", "severity"]


class PatientSerializer(serializers.ModelSerializer):
    allergies = PatientAllergySerializer(many=True, read_only=True)
    age = serializers.IntegerField(read_only=True)

    class Meta:
        model = Patient
        exclude = ["search_vector", "is_deleted", "deleted_at", "merged_into"]
        read_only_fields = ["mrn", "created_at", "updated_at", "created_by", "updated_by"]


class PatientViewSet(BranchScopedViewSet):
    queryset = Patient.objects.filter(merged_into__isnull=True).prefetch_related("allergies")
    serializer_class = PatientSerializer
    filterset_fields = ["gender", "blood_type"]
    ordering = ["-created_at"]

    def get_queryset(self):
        q = self.request.query_params.get("q")
        qs = super().get_queryset()
        return search_patients(q).filter(pk__in=qs.values("pk")).prefetch_related("allergies") if q else qs


def register(router):
    router.register("patients", PatientViewSet, basename="patient")
    router.register("patient-allergies", make_viewset(Allergy, filters=["patient", "kind"]), basename="allergy")
