from rest_framework import serializers

from apps.core.api.base import ReadOnlyBranchViewSet, make_viewset

from ..models import Account, CostCenter, JournalEntry, JournalLine


class LineSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)

    class Meta:
        model = JournalLine
        fields = ["account", "account_code", "cost_center", "description", "debit", "credit"]


class EntrySerializer(serializers.ModelSerializer):
    lines = LineSerializer(many=True, read_only=True)

    class Meta:
        model = JournalEntry
        exclude = ["is_deleted", "deleted_at"]


class JournalViewSet(ReadOnlyBranchViewSet):
    queryset = JournalEntry.objects.prefetch_related("lines__account")
    serializer_class = EntrySerializer
    filterset_fields = ["status", "kind", "date", "source_type"]
    search_fields = ["number", "description", "reference"]
    ordering = ["-date", "-pk"]


def register(router):
    router.register("journal-entries", JournalViewSet, basename="journalentry")
    router.register(
        "accounts",
        make_viewset(
            Account,
            search=["code", "name_ar", "name_en"],
            filters=["type", "is_postable"],
            ordering=["code"],
            read_only=True,
        ),
        basename="account",
    )
    router.register("cost-centers", make_viewset(CostCenter, read_only=True), basename="costcenter")
