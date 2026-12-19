import pytest
from django.urls import reverse

from apps.patients.models import Patient
from apps.patients.selectors import find_duplicates, search_patients
from apps.patients.services import merge_patients
from tests.factories import PatientFactory

pytestmark = pytest.mark.django_db


def test_mrn_is_generated():
    p = PatientFactory()
    assert p.mrn.startswith("MRN-")


def test_full_text_search_by_name_prefix_mobile_and_mrn():
    p = PatientFactory(name_ar="محمد أحمد السيد", mobile="0551234567")
    PatientFactory(name_ar="خالد علي")
    assert p in search_patients("محمد")
    assert p in search_patients("أحم")
    assert p in search_patients("0551234")
    assert list(search_patients(p.mrn)) == [p]
    assert p not in search_patients("خالد")


def test_duplicate_detection():
    p = PatientFactory(mobile="0559999999")
    assert p in find_duplicates(mobile="0559999999")
    assert not find_duplicates(mobile="0559999999", exclude_pk=p.pk).exists()


def test_form_blocks_same_national_id(client_for):
    existing = PatientFactory(national_id="1111111111")
    c = client_for("reception")
    r = c.post(
        reverse("patients:patient_create"),
        {
            "name_ar": "مريض",
            "id_type": "national",
            "national_id": "1111111111",
            "date_of_birth": "1990-01-01",
            "gender": "M",
            "mobile": "0500000001",
            "preferred_language": "ar",
        },
    )
    assert r.status_code == 200
    assert Patient.objects.filter(national_id="1111111111").count() == 1
    assert existing.mrn in r.content.decode()


def test_form_warns_on_same_mobile_but_allows_confirmation(client_for):
    PatientFactory(mobile="0500000002")
    c = client_for("reception")
    data = {
        "name_ar": "أخ المريض",
        "id_type": "national",
        "date_of_birth": "2000-01-01",
        "gender": "M",
        "mobile": "0500000002",
        "preferred_language": "ar",
    }
    assert c.post(reverse("patients:patient_create"), data).status_code == 200
    r = c.post(reverse("patients:patient_create"), {**data, "confirm_duplicate": "on"})
    assert r.status_code == 302
    assert Patient.objects.filter(mobile="0500000002").count() == 2


def test_merge_moves_related_records(branch):
    from apps.patients.models import Allergy

    primary, dup = PatientFactory(), PatientFactory(national_id=None, blood_type="O+")
    Allergy.objects.create(patient=dup, allergen="Penicillin")
    merge_patients(primary, dup)
    primary.refresh_from_db()
    assert primary.allergies.filter(allergen="Penicillin").exists()
    assert primary.blood_type == "O+"
    assert not Patient.objects.filter(pk=dup.pk).exists()
    assert Patient.all_objects.get(pk=dup.pk).merged_into == primary


def test_patient_card_pdf(client_for):
    p = PatientFactory()
    r = client_for("reception").get(reverse("patients:card", args=[p.pk]))
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf"


def test_lab_tech_cannot_register_patients(client_for):
    assert client_for("lab_tech").get(reverse("patients:patient_create")).status_code == 403


def test_patient_list_search_and_detail(client_for):
    p = PatientFactory(name_ar="سعاد محمود")
    c = client_for("reception")
    assert "سعاد" in c.get(reverse("patients:patient_list") + "?q=سعاد").content.decode()
    assert c.get(reverse("patients:patient_detail", args=[p.pk])).status_code == 200
    assert c.get(reverse("patients:tab", args=[p.pk, "overview"])).status_code == 200


def test_add_allergy(client_for):
    p = PatientFactory()
    c = client_for("doctor")
    c.post(reverse("patients:add_allergy", args=[p.pk]), {"kind": "drug", "allergen": "Aspirin", "severity": "severe"})
    assert p.allergies.filter(allergen="Aspirin").exists()


def test_patient_list_query_count(client_for, django_assert_max_num_queries):
    for _ in range(10):
        PatientFactory()
    c = client_for("reception")
    with django_assert_max_num_queries(20):
        c.get(reverse("patients:patient_list"))


def test_api_search(client_for):
    PatientFactory(name_ar="ليلى حسن")
    r = client_for("reception").get("/api/v1/patients/?q=ليلى")
    assert r.status_code == 200 and r.json()["count"] == 1
