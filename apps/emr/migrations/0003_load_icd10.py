from pathlib import Path

from django.db import migrations


def load(apps, schema_editor):
    ICD10Code = apps.get_model("emr", "ICD10Code")
    path = Path(__file__).resolve().parent.parent / "data" / "icd10_common.tsv"
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].strip():
            code = parts[0].strip()
            rows.append(ICD10Code(code=code, title_en=parts[1].strip(),
                                  title_ar=parts[2].strip() if len(parts) > 2 else "", chapter=code[0]))
    ICD10Code.objects.bulk_create(rows, ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [("emr", "0002_initial")]
    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
