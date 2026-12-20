from django.db import migrations


def forwards(apps, schema_editor):
    Account = apps.get_model("finance", "Account")
    parent = Account.objects.filter(code="41").first()
    Account.objects.get_or_create(
        code="4107",
        defaults={
            "name_ar": "أرباح وخسائر استبعاد الأصول",
            "name_en": "Gain or loss on asset disposal",
            "type": "revenue",
            "parent": parent,
            "is_postable": True,
            "system_key": "ASSET_DISPOSAL",
        },
    )


class Migration(migrations.Migration):
    dependencies = [("finance", "0002_load_chart")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
