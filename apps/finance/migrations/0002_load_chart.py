from django.db import migrations


def forwards(apps, schema_editor):
    from apps.finance.data.chart import load_chart

    load_chart(apps.get_model("finance", "Account"))


class Migration(migrations.Migration):
    dependencies = [("finance", "0001_initial")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
