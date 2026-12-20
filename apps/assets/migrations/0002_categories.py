from django.db import migrations

CATEGORIES = [
    ("medical", "أجهزة طبية", "Medical equipment", 60, 180),
    ("imaging", "أجهزة الأشعة", "Imaging equipment", 84, 90),
    ("lab", "أجهزة المختبر", "Laboratory analysers", 60, 90),
    ("dental", "تجهيزات الأسنان", "Dental units", 84, 180),
    ("it", "أجهزة الحاسب", "Computers and IT", 36, 365),
    ("furniture", "أثاث ومفروشات", "Furniture", 120, 0),
    ("vehicles", "سيارات", "Vehicles", 60, 180),
]


def load(apps, schema_editor):
    Category = apps.get_model("assets", "AssetCategory")
    for code, ar, en, life, interval in CATEGORIES:
        Category.objects.get_or_create(
            code=code,
            defaults={"name_ar": ar, "name_en": en, "useful_life_months": life, "maintenance_interval_days": interval},
        )


class Migration(migrations.Migration):
    dependencies = [("assets", "0001_initial")]
    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
