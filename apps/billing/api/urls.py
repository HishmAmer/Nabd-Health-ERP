from rest_framework import serializers

from apps.core.api.base import ReadOnlyBranchViewSet, make_viewset

from ..models import ChargeItem, InsuranceCompany, InsurancePlan, Invoice, Payment, ServiceItem


class ChargeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChargeItem
        fields = [
            "id",
            "category",
            "code",
            "description",
            "quantity",
            "unit_price",
            "discount",
            "vat_rate",
            "vat_amount",
            "patient_amount",
            "insurer_amount",
        ]


class InvoiceSerializer(serializers.ModelSerializer):
    lines = ChargeSerializer(many=True, read_only=True)
    balance = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model = Invoice
        exclude = ["is_deleted", "deleted_at"]


class InvoiceViewSet(ReadOnlyBranchViewSet):
    queryset = Invoice.objects.select_related("patient").prefetch_related("lines")
    serializer_class = InvoiceSerializer
    filterset_fields = ["patient", "status", "kind", "visit"]
    search_fields = ["number", "patient__mrn"]
    ordering = ["-created_at"]


def register(router):
    router.register("invoices", InvoiceViewSet, basename="invoice")
    router.register(
        "payments", make_viewset(Payment, filters=["invoice", "method"], read_only=True), basename="payment"
    )
    router.register(
        "services",
        make_viewset(
            ServiceItem, search=["code", "name_ar", "name_en"], filters=["category", "is_active"], read_only=True
        ),
        basename="serviceitem",
    )
    router.register("insurance-companies", make_viewset(InsuranceCompany, read_only=True), basename="insurancecompany")
    router.register(
        "insurance-plans", make_viewset(InsurancePlan, filters=["company"], read_only=True), basename="insuranceplan"
    )
