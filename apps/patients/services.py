from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from .models import Patient


@transaction.atomic
def merge_patients(primary: Patient, duplicate: Patient):
    """Move every record that points at ``duplicate`` onto ``primary``, then archive the duplicate."""
    if primary.pk == duplicate.pk:
        raise ValidationError(_("Choose two different files."))
    if duplicate.merged_into_id:
        raise ValidationError(_("This file was already merged."))
    for rel in Patient._meta.related_objects:
        if rel.related_model is Patient:
            continue
        if rel.one_to_many or rel.one_to_one:
            manager = rel.related_model._base_manager
            manager.filter(**{rel.field.name: duplicate}).update(**{rel.field.name: primary})
        elif rel.many_to_many:
            through = rel.through._base_manager if hasattr(rel, "through") else None
            if through is not None:
                through.filter(**{rel.field.m2m_reverse_field_name(): duplicate}).update(
                    **{rel.field.m2m_reverse_field_name(): primary}
                )
    for field in (
        "national_id",
        "email",
        "blood_type",
        "chronic_conditions",
        "emergency_name",
        "emergency_phone",
        "name_en",
        "address",
    ):
        if not getattr(primary, field) and getattr(duplicate, field):
            if field == "national_id":
                continue  # unique: copied below after the duplicate releases it
            setattr(primary, field, getattr(duplicate, field))
    dup_national_id = duplicate.national_id
    duplicate.merged_into = primary
    duplicate.national_id = None
    duplicate.save()
    duplicate.delete()
    if not primary.national_id and dup_national_id:
        primary.national_id = dup_national_id
    primary.save()
    return primary
