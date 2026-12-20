from django.db import migrations

# Saudi labour law defaults; HR can edit them.
LEAVE_TYPES = [
    ("annual", "إجازة سنوية", "Annual leave", 21, 100, False),
    ("sick", "إجازة مرضية", "Sick leave", 30, 100, True),
    ("unpaid", "إجازة بدون راتب", "Unpaid leave", 0, 0, False),
    ("maternity", "إجازة وضع", "Maternity leave", 70, 100, True),
    ("bereavement", "إجازة وفاة", "Bereavement leave", 5, 100, False),
    ("marriage", "إجازة زواج", "Marriage leave", 5, 100, False),
    ("hajj", "إجازة حج", "Hajj leave", 10, 100, False),
]


def load(apps, schema_editor):
    LeaveType = apps.get_model("hr", "LeaveType")
    for code, ar, en, days, pay, doc in LEAVE_TYPES:
        LeaveType.objects.get_or_create(
            code=code,
            defaults={"name_ar": ar, "name_en": en, "annual_days": days, "pay_percent": pay, "needs_attachment": doc},
        )


class Migration(migrations.Migration):
    dependencies = [("hr", "0002_payroll_attendance_leave")]
    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
