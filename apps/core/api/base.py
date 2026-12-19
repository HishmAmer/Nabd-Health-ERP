from rest_framework import serializers, viewsets

from apps.core.branching import default_branch, resolve_branch


class BranchScopedViewSet(viewsets.ModelViewSet):
    """Every API list is limited to the caller's branch unless they hold all-branch access."""

    def get_queryset(self):
        qs = super().get_queryset()
        branch = resolve_branch(self.request.user, getattr(self.request, "session", None))
        if hasattr(qs, "for_branch"):
            qs = qs.for_branch(branch)
        return qs

    def perform_create(self, serializer):
        model = serializer.Meta.model
        extra = {}
        if any(f.name == "branch" for f in model._meta.fields) and "branch" not in serializer.validated_data:
            extra["branch"] = default_branch(self.request)
        serializer.save(**extra)

    def perform_destroy(self, instance):
        instance.delete()


class ReadOnlyBranchViewSet(BranchScopedViewSet):
    http_method_names = ["get", "head", "options"]


def make_serializer(model_cls, fields="__all__", read_only=(), extra_meta=None):
    meta_attrs = {"model": model_cls, "fields": fields, "read_only_fields": tuple(read_only)}
    meta_attrs.update(extra_meta or {})
    Meta = type("Meta", (), meta_attrs)
    return type(f"{model_cls.__name__}Serializer", (serializers.ModelSerializer,), {"Meta": Meta})


def make_viewset(
    model_cls, serializer_class=None, search=(), filters=(), ordering=("-id",), read_only=False, select_related=()
):
    base = ReadOnlyBranchViewSet if read_only else BranchScopedViewSet
    qs = model_cls._default_manager.all()
    if select_related:
        qs = qs.select_related(*select_related)
    attrs = {
        "queryset": qs,
        "serializer_class": serializer_class or make_serializer(model_cls),
        "search_fields": list(search),
        "filterset_fields": list(filters),
        "ordering": list(ordering),
    }
    return type(f"{model_cls.__name__}ViewSet", (base,), attrs)
