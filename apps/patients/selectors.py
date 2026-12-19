from django.contrib.postgres.search import SearchQuery, SearchRank
from django.db.models import Q

from .models import Patient


def search_patients(q, branch=None):
    """Full-text match on names (prefix-aware), plus exact-ish match on file number, mobile and ID."""
    q = (q or "").strip()
    qs = Patient.objects.filter(merged_into__isnull=True)
    if not q:
        return qs.order_by("-created_at")
    terms = [t for t in q.replace(":", " ").split() if t]
    tsquery = " & ".join(f"{t}:*" for t in terms)
    query = SearchQuery(tsquery, search_type="raw", config="simple")
    return (
        qs.filter(Q(search_vector=query) | Q(mrn__icontains=q) | Q(mobile__contains=q) | Q(national_id=q))
        .annotate(rank=SearchRank("search_vector", query))
        .order_by("-rank", "name_ar")
    )


def find_duplicates(national_id=None, mobile=None, exclude_pk=None):
    cond = Q()
    if national_id:
        cond |= Q(national_id=national_id)
    if mobile:
        cond |= Q(mobile=mobile)
    if not cond:
        return Patient.objects.none()
    qs = Patient.objects.filter(cond, merged_into__isnull=True)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs


def drug_allergies(patient):
    return list(patient.allergies.filter(kind="drug").values_list("allergen", flat=True))
