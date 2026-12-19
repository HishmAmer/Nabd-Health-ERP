from decimal import Decimal

from django.db import transaction

from .data import catalogue as data
from .models import LabPanel, LabTest, ReferenceRange


def _d(value):
    return None if value is None else Decimal(str(value))


@transaction.atomic
def load_catalogue():
    """Idempotent: creates missing tests, ranges, panels, imaging exams and report templates."""
    created = 0
    for code, ar, en, cat, sample, unit, decimals, price, ranges in data.TESTS:
        test, new = LabTest.objects.get_or_create(
            code=code,
            defaults={
                "name_ar": ar,
                "name_en": en,
                "category": cat,
                "sample_type": sample,
                "unit": unit,
                "decimals": decimals,
                "price": Decimal(price),
            },
        )
        created += new
        if new:
            ReferenceRange.objects.bulk_create(
                [
                    ReferenceRange(
                        test=test,
                        gender=g,
                        age_min_years=a0,
                        age_max_years=a1,
                        low=_d(lo),
                        high=_d(hi),
                        critical_low=_d(cl),
                        critical_high=_d(ch),
                    )
                    for g, a0, a1, lo, hi, cl, ch in ranges
                ]
            )
    for code, ar, en, cat, sample, choices, normal, price in data.CHOICE_TESTS:
        _t, new = LabTest.objects.get_or_create(
            code=code,
            defaults={
                "name_ar": ar,
                "name_en": en,
                "category": cat,
                "sample_type": sample,
                "result_type": "choice",
                "choices": choices,
                "normal_choice": normal,
                "price": Decimal(price),
            },
        )
        created += new
    for code, ar, en, codes, price in data.PANELS:
        panel, new = LabPanel.objects.get_or_create(
            code=code, defaults={"name_ar": ar, "name_en": en, "price": Decimal(price)}
        )
        if new:
            panel.tests.set(LabTest.objects.filter(code__in=codes))
    try:
        from apps.radiology.models import RadExam, ReportTemplate
    except ImportError:
        return created
    for code, ar, en, modality, part, price, minutes, contrast in data.EXAMS:
        RadExam.objects.get_or_create(
            code=code,
            defaults={
                "name_ar": ar,
                "name_en": en,
                "modality": modality,
                "body_part": part,
                "price": Decimal(price),
                "duration_minutes": minutes,
                "contrast": contrast,
            },
        )
    for name, modality, exam_code, findings, impression in data.TEMPLATES:
        ReportTemplate.objects.get_or_create(
            name=name,
            defaults={
                "modality": modality,
                "exam": RadExam.objects.filter(code=exam_code).first(),
                "findings": findings,
                "impression": impression,
            },
        )
    return created
