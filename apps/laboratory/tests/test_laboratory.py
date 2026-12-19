from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from apps.emr import services as emr
from apps.laboratory import services
from apps.laboratory.catalogue import load_catalogue
from apps.laboratory.models import LabOrder, LabPanel, LabTest
from apps.laboratory.selectors import flag_for, patient_result_series, reference_range_for
from apps.notifications.models import InAppNotification, Message
from tests.factories import ClinicFactory, DoctorFactory, PatientFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def catalogue():
    load_catalogue()


@pytest.fixture
def lab_user(make_user):
    return make_user("lab_tech")


@pytest.fixture
def doctor(make_user, branch):
    user = make_user("doctor")
    return DoctorFactory(branch=branch, user=user)


def _order(user, branch, doctor=None, codes=("HGB", "K"), patient=None, **kw):
    tests = LabTest.objects.filter(code__in=codes)
    return services.create_lab_order(
        patient=patient or PatientFactory(), user=user, tests=tests, doctor=doctor, branch=branch, **kw
    )


def _to_bench(order, user):
    services.advance(order, user, "collect")
    services.advance(order, user, "receive")


def test_reference_range_prefers_sex_and_age(catalogue):
    hgb = LabTest.objects.get(code="HGB")
    man = PatientFactory(gender="M", date_of_birth=date(1980, 1, 1))
    child = PatientFactory(gender="F", date_of_birth=date.today().replace(year=date.today().year - 8))
    assert reference_range_for(hgb, man).low == Decimal("13.5")
    assert reference_range_for(hgb, child).gender == ""


@pytest.mark.parametrize("value,flag", [("3.4", "L"), ("4.2", ""), ("5.5", "H"), ("2.4", "LL"), ("6.6", "HH")])
def test_flags(catalogue, value, flag):
    k = LabTest.objects.get(code="K")
    assert flag_for(Decimal(value), k.ranges.get()) == flag


def test_panel_expands_and_bills_once(catalogue, lab_user, branch):
    cbc = LabPanel.objects.get(code="CBC")
    order = services.create_lab_order(
        patient=PatientFactory(),
        user=lab_user,
        panels=[cbc],
        tests=LabTest.objects.filter(code__in=["HGB", "CRP"]),
        branch=branch,
    )
    assert order.items.count() == 7  # six CBC tests + CRP; HGB is not duplicated
    assert sum(i.price for i in order.items.all()) == cbc.price + LabTest.objects.get(code="CRP").price


def test_empty_order_is_rejected(lab_user, branch):
    with pytest.raises(ValidationError):
        services.create_lab_order(patient=PatientFactory(), user=lab_user, branch=branch)


def test_full_workflow_with_critical_alert(
    catalogue, lab_user, doctor, branch, make_user, django_capture_on_commit_callbacks
):
    order = _order(lab_user, branch, doctor=doctor)
    with pytest.raises(ValidationError):
        services.enter_results(order, lab_user, {})
    _to_bench(order, lab_user)
    items = {i.test.code: i for i in order.items.select_related("test")}
    with django_capture_on_commit_callbacks(execute=True):
        services.enter_results(order, lab_user, {items["K"].pk: "7.1"})
    order.refresh_from_db()
    assert order.status == "in_progress"
    k = order.items.get(test__code="K")
    assert k.flag == "HH" and k.reference == "3.5 – 5.1" and k.unit == "mmol/L"
    assert InAppNotification.objects.filter(user=doctor.user, level="danger").exists()
    with django_capture_on_commit_callbacks(execute=True):
        services.enter_results(order, lab_user, {items["HGB"].pk: "14,2"})
    order.refresh_from_db()
    assert order.status == "resulted"
    assert order.items.get(test__code="HGB").value == "14.2"
    with django_capture_on_commit_callbacks(execute=True):
        services.verify_order(order, lab_user)
    order.refresh_from_db()
    assert order.status == "verified" and order.verified_by == lab_user
    assert Message.objects.filter(template_code="lab_result_ready").exists()
    with pytest.raises(ValidationError):
        services.cancel_order(order, lab_user)


def test_verify_requires_approve_permission(catalogue, make_user, branch):
    reception = make_user("reception")
    tech = make_user("lab_tech")
    order = _order(tech, branch, codes=("K",))
    _to_bench(order, tech)
    services.enter_results(order, tech, {order.items.get().pk: "4"})
    order.refresh_from_db()
    with pytest.raises(PermissionDenied):
        services.verify_order(order, reception)


def test_invalid_numeric_result(catalogue, lab_user, branch):
    order = _order(lab_user, branch, codes=("K",))
    _to_bench(order, lab_user)
    with pytest.raises(ValidationError):
        services.enter_results(order, lab_user, {order.items.get().pk: "high"})


def test_choice_result_flags_abnormal(catalogue, lab_user, branch):
    order = _order(lab_user, branch, codes=("HBSAG",))
    _to_bench(order, lab_user)
    services.enter_results(order, lab_user, {order.items.get().pk: "Reactive"})
    assert order.items.get().flag == "A"


def test_cancel_before_results(catalogue, lab_user, branch):
    order = _order(lab_user, branch)
    services.cancel_order(order, lab_user, "Duplicate")
    assert order.status == "cancelled"
    assert set(order.items.values_list("status", flat=True)) == {"cancelled"}


def test_result_series_for_charts(catalogue, lab_user, branch):
    patient = PatientFactory()
    for value in ("4.0", "4.6"):
        order = _order(lab_user, branch, codes=("K",), patient=patient)
        _to_bench(order, lab_user)
        services.enter_results(order, lab_user, {order.items.get().pk: value})
        order.refresh_from_db()
        services.verify_order(order, lab_user)
    assert patient_result_series(patient)["K"]["values"] == [4.0, 4.6]


def test_views_and_pdfs(catalogue, client_for, branch):
    c = client_for("lab_tech")
    order = _order(c.user, branch)
    assert c.get(reverse("laboratory:worklist")).status_code == 200
    assert c.get(reverse("laboratory:worklist") + "?stage=collect", HTTP_HX_TARGET="lab-worklist").status_code == 200
    assert c.get(reverse("laboratory:laborder_detail", args=[order.pk])).status_code == 200
    c.post(reverse("laboratory:action", args=[order.pk, "collect"]))
    c.post(reverse("laboratory:action", args=[order.pk, "receive"]))
    data = {f"r_{i.pk}": "4.1" if i.test.code == "K" else "13" for i in order.items.all()}
    c.post(reverse("laboratory:results", args=[order.pk]), data)
    c.post(reverse("laboratory:action", args=[order.pk, "verify"]))
    order.refresh_from_db()
    assert order.status == "verified"
    assert c.get(reverse("laboratory:labels", args=[order.pk]))["Content-Type"] == "application/pdf"
    assert c.get(reverse("laboratory:report_pdf", args=[order.pk]))["Content-Type"] == "application/pdf"
    token = services.verification_token(order)
    from django.test import Client

    anon = Client()
    assert anon.get(reverse("laboratory:verify", args=[token])).status_code == 200
    assert anon.get(reverse("laboratory:verify", args=["forged"])).status_code == 404


def test_new_order_form(catalogue, client_for):
    c = client_for("doctor")
    patient = PatientFactory()
    assert c.get(reverse("laboratory:order_new") + f"?patient={patient.pk}").status_code == 200
    res = c.post(
        reverse("laboratory:order_new"),
        {"patient": patient.pk, "priority": "urgent", "panels": [LabPanel.objects.get(code="LIPID").pk]},
    )
    order = LabOrder.objects.get(patient=patient)
    assert res.status_code == 302 and order.items.count() == 4 and order.priority == "urgent"


def test_other_branch_order_hidden(catalogue, client_for, lab_user, branch, other_branch):
    order = _order(lab_user, branch)
    c = client_for("lab_tech", branch_obj=other_branch)
    assert c.get(reverse("laboratory:laborder_detail", args=[order.pk])).status_code == 404


def test_visit_orders_panel(catalogue, client, make_user, branch):
    user = make_user("doctor")
    doctor = DoctorFactory(branch=branch, user=user)
    visit = emr.open_visit(patient=PatientFactory(), doctor=doctor, clinic=ClinicFactory(branch=branch))
    client.force_login(user)
    url = reverse("laboratory:visit_orders", args=[visit.pk])
    assert client.get(url).status_code == 200
    client.post(url, {"kind": "lab", "tests": [LabTest.objects.get(code="TSH").pk], "priority": "routine"})
    from apps.radiology.models import RadExam

    client.post(url, {"kind": "rad", "exams": [RadExam.objects.get(code="XR-CHEST").pk], "priority": "routine"})
    assert visit.lab_orders.count() == 1 and visit.rad_orders.count() == 1
    assert visit.lab_orders.get().doctor == doctor
    assert client.get(reverse("laboratory:patient_recent", args=[visit.patient_id])).status_code == 200
    res = client.get(reverse("patients:tab", args=[visit.patient_id, "lab"]))
    assert res.status_code == 200
    assert client.get(reverse("patients:tab", args=[visit.patient_id, "radiology"])).status_code == 200


def test_api_create_and_list(catalogue, client_for):
    c = client_for("doctor")
    patient = PatientFactory()
    res = c.post(
        "/api/v1/lab-orders/",
        {"patient": patient.pk, "tests": [LabTest.objects.get(code="K").pk]},
        content_type="application/json",
    )
    assert res.status_code == 201, res.content
    assert c.get("/api/v1/lab-orders/").json()["count"] == 1
