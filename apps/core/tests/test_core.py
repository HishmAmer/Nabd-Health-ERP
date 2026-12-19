import datetime

import pytest
from django.urls import reverse

from apps.core.models import Clinic, NumberSequence
from apps.core.numbering import next_number
from tests.factories import ClinicFactory

pytestmark = pytest.mark.django_db


def test_numbers_are_sequential_and_reset_each_year():
    first = next_number("invoice", when=datetime.date(2026, 5, 1))
    second = next_number("invoice", when=datetime.date(2026, 5, 2))
    assert first == "INV-2026-000001"
    assert second == "INV-2026-000002"
    assert next_number("invoice", when=datetime.date(2027, 1, 1)) == "INV-2027-000001"


def test_number_pattern_is_customisable():
    NumberSequence.objects.create(doc_type="patient", prefix="P", pattern="{prefix}{seq}", padding=4)
    assert next_number("patient") == "P0001"


def test_soft_delete_hides_but_keeps_rows(branch):
    clinic = ClinicFactory(branch=branch)
    clinic.delete()
    assert not Clinic.objects.filter(pk=clinic.pk).exists()
    assert Clinic.all_objects.get(pk=clinic.pk).is_deleted


def test_queryset_delete_is_soft(branch):
    ClinicFactory(branch=branch)
    Clinic.objects.all().delete()
    assert Clinic.all_objects.filter(is_deleted=True).count() == 1


def test_branch_user_sees_only_own_branch(client_for, branch, other_branch):
    ClinicFactory(branch=branch, name_ar="عيادة الفرع الأول")
    ClinicFactory(branch=other_branch, name_ar="عيادة الفرع الثاني")
    c = client_for("complex_manager")
    body = c.get(reverse("core:clinic_list")).content.decode()
    assert "عيادة الفرع الأول" in body
    assert "عيادة الفرع الثاني" not in body


def test_all_branch_user_sees_every_branch(admin_client, branch, other_branch):
    ClinicFactory(branch=branch, name_ar="عيادة أ")
    ClinicFactory(branch=other_branch, name_ar="عيادة ب")
    body = admin_client.get(reverse("core:clinic_list")).content.decode()
    assert "عيادة أ" in body and "عيادة ب" in body


def test_branch_switch_limits_all_branch_user(admin_client, branch, other_branch):
    ClinicFactory(branch=branch, name_ar="عيادة أ")
    ClinicFactory(branch=other_branch, name_ar="عيادة ب")
    admin_client.post(reverse("core:set_branch"), {"branch": other_branch.pk})
    body = admin_client.get(reverse("core:clinic_list")).content.decode()
    assert "عيادة ب" in body and "عيادة أ" not in body


def test_htmx_list_returns_table_partial(admin_client, branch):
    ClinicFactory(branch=branch)
    r = admin_client.get(reverse("core:clinic_list"), HTTP_HX_REQUEST="true", HTTP_HX_TARGET="crud-table")
    assert r.status_code == 200
    assert b"<html" not in r.content


def test_crud_export_xlsx_and_pdf(admin_client, branch):
    ClinicFactory(branch=branch)
    r = admin_client.get(reverse("core:clinic_list") + "?export=xlsx")
    assert r["Content-Type"].startswith("application/vnd.openxmlformats")
    r = admin_client.get(reverse("core:clinic_list") + "?export=pdf")
    assert r["Content-Type"] == "application/pdf"


def test_create_via_crud_stamps_branch(client_for, branch):
    from tests.factories import SpecialtyFactory

    c = client_for("system_admin")
    spec = SpecialtyFactory()
    r = c.post(
        reverse("core:clinic_create"), {"code": "X1", "name_ar": "عيادة", "specialty": spec.pk, "is_active": "on"}
    )
    assert r.status_code == 302
    assert Clinic.objects.get(code="X1").branch == branch


def test_audit_log_records_changes(admin_client, branch):
    from auditlog.models import LogEntry

    clinic = ClinicFactory(branch=branch)
    clinic.room = "12"
    clinic.save()
    assert LogEntry.objects.get_for_object(clinic).filter(action=LogEntry.Action.UPDATE).exists()


def test_global_search_finds_screens(admin_client):
    r = admin_client.get(reverse("core:search") + "?q=Sett")
    assert r.status_code == 200


def test_settings_requires_permission(client_for):
    assert client_for("reception").get(reverse("core:settings")).status_code == 403


def test_every_icon_in_templates_and_navigation_is_vendored():
    import json
    import re
    from pathlib import Path

    from django.conf import settings

    from apps.core.navigation import NAVIGATION

    icons = json.loads((Path(settings.BASE_DIR) / "apps/core/icons.json").read_text())
    used = set()
    for path in Path(settings.BASE_DIR).glob("**/templates/**/*.html"):
        if ".venv" in path.parts or "node_modules" in path.parts:
            continue
        used |= set(re.findall(r'{%\s*icon\s+"([a-z0-9-]+)"', path.read_text(encoding="utf-8")))
    for section in NAVIGATION:
        for entry in section[1]:
            used.add(entry[1])
    assert sorted(used - set(icons)) == []
