import json
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.emr import services
from apps.emr.models import ICD10Code, Prescription
from apps.emr.selectors import patient_timeline, search_icd10
from apps.pharmacy.models import DrugInteraction
from tests.factories import ClinicFactory, DoctorFactory, DrugFactory, PatientFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def doctor_user(make_user, branch):
    user = make_user("doctor")
    DoctorFactory(branch=branch, user=user)
    return user


@pytest.fixture
def visit(doctor_user, branch):
    clinic = ClinicFactory(branch=branch)
    return services.open_visit(patient=PatientFactory(), doctor=doctor_user.employee, clinic=clinic)


@pytest.fixture
def icd():
    return ICD10Code.objects.get_or_create(code="J06.9", defaults={"title_en": "Acute URTI"})[0]


def test_icd10_codes_are_loaded_and_searchable():
    assert ICD10Code.objects.count() >= 100
    assert search_icd10("E11").exists()


def test_bmi_is_computed(visit, doctor_user):
    services.update_visit(visit, doctor_user, {"weight": Decimal("80"), "height": Decimal("180")})
    visit.refresh_from_db()
    assert visit.bmi == Decimal("24.7")


def test_only_treating_doctor_edits_notes(visit, make_user, branch):
    other = make_user("doctor")
    DoctorFactory(branch=branch, user=other)
    with pytest.raises(PermissionDenied):
        services.update_visit(visit, other, {"assessment": "x"})
    nurse = make_user("nurse")
    services.update_visit(visit, nurse, {"pulse": 80})
    with pytest.raises(PermissionDenied):
        services.update_visit(visit, nurse, {"assessment": "x"})


def test_sign_requires_diagnosis_then_locks(visit, doctor_user, icd):
    with pytest.raises(ValidationError):
        services.sign_visit(visit, doctor_user)
    services.add_diagnosis(visit, doctor_user, icd, primary=True)
    services.sign_visit(visit, doctor_user)
    visit.refresh_from_db()
    assert visit.is_locked
    with pytest.raises(ValidationError):
        services.update_visit(visit, doctor_user, {"plan": "changed"})
    services.add_addendum(visit, doctor_user, "Result reviewed by phone.")
    assert visit.addenda.count() == 1


def test_addendum_not_allowed_on_open_visit(visit, doctor_user):
    with pytest.raises(ValidationError):
        services.add_addendum(visit, doctor_user, "text")


def test_allergy_blocks_until_override(visit, doctor_user):
    visit.patient.allergies.create(kind="drug", allergen="Penicillin", severity="severe")
    amox = DrugFactory(generic_name="amoxicillin", allergy_class="Penicillin")
    lines = [{"item": amox, "frequency": "tid", "duration_days": 7}]
    with pytest.raises(services.PrescriptionBlocked) as exc:
        services.create_prescription(visit, doctor_user, lines)
    assert exc.value.warnings[0].level == "allergy"
    rx, _w = services.create_prescription(visit, doctor_user, lines, override_reason="Desensitised, monitored")
    assert rx.items.get().quantity == 21
    assert rx.override_reason


def test_major_interaction_blocks_and_minor_does_not(visit, doctor_user):
    warfarin = DrugFactory(generic_name="Warfarin")
    aspirin = DrugFactory(generic_name="Aspirin")
    para = DrugFactory(generic_name="Paracetamol")
    DrugInteraction.objects.create(drug_a="warfarin", drug_b="aspirin", severity="major", description="Bleeding")
    DrugInteraction.objects.create(drug_a="paracetamol", drug_b="warfarin", severity="minor", description="INR")
    with pytest.raises(services.PrescriptionBlocked):
        services.create_prescription(visit, doctor_user, [{"item": warfarin}, {"item": aspirin}])
    _rx, warnings = services.create_prescription(visit, doctor_user, [{"item": warfarin}, {"item": para}])
    assert [w.level for w in warnings] == ["minor"]


def test_interaction_with_active_prescription_is_detected(visit, doctor_user):
    warfarin = DrugFactory(generic_name="warfarin")
    aspirin = DrugFactory(generic_name="aspirin")
    DrugInteraction.objects.create(drug_a="aspirin", drug_b="warfarin", severity="moderate", description="x")
    services.create_prescription(visit, doctor_user, [{"item": warfarin}])
    warnings = services.check_prescription_safety(visit.patient, [aspirin])
    assert [w.level for w in warnings] == ["moderate"]


def test_duplicate_therapy_warning(visit, doctor_user):
    drug = DrugFactory(generic_name="metformin")
    services.create_prescription(visit, doctor_user, [{"item": drug}])
    warnings = services.check_prescription_safety(visit.patient, [DrugFactory(generic_name="Metformin")])
    assert warnings[0].level == "duplicate" and not warnings[0].blocking


def test_cancel_prescription(visit, doctor_user):
    rx, _ = services.create_prescription(visit, doctor_user, [{"item": DrugFactory()}])
    services.cancel_prescription(rx, doctor_user)
    assert rx.status == "cancelled"


def test_timeline_merges_visits_and_prescriptions(visit, doctor_user):
    services.create_prescription(visit, doctor_user, [{"item": DrugFactory()}])
    kinds = {e["kind"] for e in patient_timeline(visit.patient)}
    assert kinds == {"visit", "rx"}


def test_workspace_and_prescribe_views(client, visit, doctor_user, icd):
    client.force_login(doctor_user)
    url = reverse("emr:visit_workspace", args=[visit.pk])
    assert client.get(url).status_code == 200
    drug = DrugFactory()
    res = client.post(
        reverse("emr:prescribe", args=[visit.pk]),
        {"lines": json.dumps([{"item": drug.pk, "dose": "1", "frequency": "bid", "duration_days": 3}])},
    )
    assert res.status_code == 200
    rx = Prescription.objects.get(visit=visit)
    assert rx.items.get().quantity == 6
    assert client.get(reverse("emr:prescription_pdf", args=[rx.pk])).status_code == 200
    res = client.post(reverse("emr:prescribe", args=[visit.pk]), {"lines": "not json"})
    assert res.status_code == 200
    client.post(reverse("emr:add_dx", args=[visit.pk]), {"code": icd.pk})
    client.post(reverse("emr:sign", args=[visit.pk]))
    visit.refresh_from_db()
    assert visit.status == "signed"
    assert client.get(reverse("emr:visit_pdf", args=[visit.pk])).status_code == 200


def test_other_branch_visit_is_hidden(client_for, visit, other_branch):
    c = client_for("doctor", branch_obj=other_branch)
    assert c.get(reverse("emr:visit_workspace", args=[visit.pk])).status_code == 404


def test_patient_tabs_render(client, visit, doctor_user):
    client.force_login(doctor_user)
    services.update_visit(visit, doctor_user, {"weight": Decimal("70"), "pulse": 70})
    for tab in ("timeline", "visits", "prescriptions"):
        res = client.get(reverse("patients:tab", args=[visit.patient_id, tab]))
        assert res.status_code == 200, tab


def test_workspace_query_count_is_bounded(client, visit, doctor_user, icd):
    client.force_login(doctor_user)
    services.add_diagnosis(visit, doctor_user, icd)
    for _ in range(3):
        services.create_prescription(visit, doctor_user, [{"item": DrugFactory()}, {"item": DrugFactory()}])
    url = reverse("emr:visit_workspace", args=[visit.pk])
    client.get(url)
    with CaptureQueriesContext(connection) as ctx:
        client.get(url)
    baseline = len(ctx)
    services.create_prescription(visit, doctor_user, [{"item": DrugFactory()}, {"item": DrugFactory()}])
    with CaptureQueriesContext(connection) as ctx:
        client.get(url)
    assert len(ctx) == baseline


def test_api_lists_visits_read_only(client, visit, doctor_user):
    client.force_login(doctor_user)
    res = client.get("/api/v1/visits/")
    assert res.status_code == 200 and res.json()["count"] == 1
    assert client.post("/api/v1/visits/", {}).status_code == 405
    assert client.get("/api/v1/icd10/?q=E11").status_code == 200
