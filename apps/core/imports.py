"""Excel import of initial data. Rows are upserted by their natural key so re-running is safe."""

from decimal import Decimal, InvalidOperation

from django.db import transaction

TEMPLATES = {
    "patients": [
        "mrn",
        "name_ar",
        "name_en",
        "national_id",
        "date_of_birth",
        "gender",
        "mobile",
        "nationality",
        "blood_type",
    ],
    "items": [
        "sku",
        "name_ar",
        "name_en",
        "kind",
        "is_drug",
        "generic_name",
        "strength",
        "unit",
        "reorder_level",
        "sale_price",
    ],
    "prices": ["code", "name_ar", "name_en", "category", "price"],
}


def _rows(job):
    from openpyxl import load_workbook

    wb = load_workbook(job.file, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    headers = [str(h).strip() if h else "" for h in next(rows, [])]
    for idx, row in enumerate(rows, start=2):
        if not any(row):
            continue
        yield idx, {h: (v.strip() if isinstance(v, str) else v) for h, v in zip(headers, row, strict=False) if h}


def _dec(value, default="0"):
    try:
        return Decimal(str(value if value not in (None, "") else default))
    except InvalidOperation:
        raise ValueError(f"invalid number: {value}")


def import_patient(data, branch):
    from apps.patients.models import Patient

    key = data.get("national_id") or None
    obj = Patient.objects.filter(national_id=key).first() if key else None
    if obj is None and data.get("mrn"):
        obj = Patient.objects.filter(mrn=data["mrn"]).first()
    created = obj is None
    obj = obj or Patient(branch=branch)
    for f in ("name_ar", "name_en", "national_id", "mobile", "nationality", "blood_type"):
        if data.get(f) not in (None, ""):
            setattr(obj, f, str(data[f]))
    if data.get("gender"):
        obj.gender = str(data["gender"]).upper()[0]
    if data.get("date_of_birth"):
        obj.date_of_birth = data["date_of_birth"]
    if data.get("mrn") and created:
        obj.mrn = str(data["mrn"])
    obj.full_clean(exclude=["mrn", "search_vector"])
    obj.save()
    return created


def import_item(data, branch):
    from apps.inventory.models import Item, UnitOfMeasure

    unit, _ = UnitOfMeasure.objects.get_or_create(
        code=str(data.get("unit") or "EA"), defaults={"name_ar": data.get("unit") or "وحدة"}
    )
    obj, created = Item.objects.get_or_create(sku=str(data["sku"]), defaults={"name_ar": data["name_ar"], "unit": unit})
    obj.name_ar = data.get("name_ar") or obj.name_ar
    obj.name_en = data.get("name_en") or obj.name_en
    obj.kind = data.get("kind") or obj.kind
    obj.is_drug = str(data.get("is_drug", "")).lower() in {"1", "true", "yes", "نعم"}
    obj.generic_name = data.get("generic_name") or obj.generic_name
    obj.strength = data.get("strength") or obj.strength
    obj.unit = unit
    obj.reorder_level = _dec(data.get("reorder_level"))
    obj.sale_price = _dec(data.get("sale_price"))
    obj.save()
    return created


def import_price(data, branch):
    from apps.billing.models import ServiceItem

    obj, created = ServiceItem.objects.get_or_create(
        code=str(data["code"]),
        defaults={
            "name_ar": data["name_ar"],
            "category": data.get("category") or "procedure",
            "price": _dec(data.get("price")),
        },
    )
    obj.name_ar = data.get("name_ar") or obj.name_ar
    obj.name_en = data.get("name_en") or obj.name_en
    obj.price = _dec(data.get("price"), obj.price)
    if data.get("category"):
        obj.category = data["category"]
    obj.save()
    return created


HANDLERS = {"patients": import_patient, "items": import_item, "prices": import_price}


def run_import(job, branch=None):
    handler = HANDLERS[job.kind]
    errors, created, updated = [], 0, 0
    for line, data in _rows(job):
        try:
            with transaction.atomic():
                if handler(data, branch):
                    created += 1
                else:
                    updated += 1
        except Exception as exc:  # one bad row must not stop the rest of the file
            errors.append(f"#{line}: {exc}")
    job.created_count, job.updated_count, job.errors = created, updated, errors[:200]
    job.status = "failed" if errors and not (created or updated) else ("partial" if errors else "completed")
    job.save()
    return job
