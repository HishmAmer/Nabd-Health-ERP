from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.laboratory.catalogue import load_catalogue
from apps.notifications.models import Message
from apps.radiology import services
from apps.radiology.models import RadExam, RadOrder
from tests.factories import PatientFactory

pytestmark = pytest.mark.django_db

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture(autouse=True)
def catalogue():
    load_catalogue()


@pytest.fixture
def tech(make_user):
    return make_user("radiology_tech")


def _order(user, branch, code="XR-CHEST"):
    return services.create_rad_orders(
        patient=PatientFactory(), user=user, branch=branch, exams=[RadExam.objects.get(code=code)]
    )[0]


def test_one_order_per_exam_with_price(tech, branch):
    exams = RadExam.objects.filter(code__in=["XR-CHEST", "US-ABD"])
    orders = services.create_rad_orders(patient=PatientFactory(), user=tech, exams=exams, branch=branch)
    assert len(orders) == 2 and {o.price for o in orders} == {e.price for e in exams}
    assert orders[0].number != orders[1].number


def test_full_workflow(tech, branch, django_capture_on_commit_callbacks):
    order = _order(tech, branch)
    with pytest.raises(ValidationError):
        services.save_report(order, tech, "x", "")
    services.schedule(order, tech, timezone.now() + timedelta(hours=2))
    services.mark_performed(order, tech, "1.2.840.1")
    with pytest.raises(ValidationError):
        services.save_report(order, tech, "  ", "")
    services.save_report(order, tech, "Clear lungs.", "Normal.")
    with pytest.raises(ValidationError):
        services.cancel_order(order, tech)
    with django_capture_on_commit_callbacks(execute=True):
        services.verify_report(order, tech)
    assert order.status == "verified"
    assert Message.objects.filter(template_code="radiology_report_ready").exists()


def test_verify_needs_permission(make_user, tech, branch):
    order = _order(tech, branch)
    services.mark_performed(order, tech)
    services.save_report(order, tech, "Findings", "")
    with pytest.raises(PermissionDenied):
        services.verify_report(order, make_user("reception"))


def test_upload_validation(tech, branch):
    order = _order(tech, branch)
    services.mark_performed(order, tech)
    services.add_image(order, tech, SimpleUploadedFile("film.png", PNG, content_type="image/png"))
    with pytest.raises(ValidationError):
        services.add_image(order, tech, SimpleUploadedFile("run.exe", b"MZ", content_type="application/octet-stream"))
    assert order.images.count() == 1


def test_pacs_link(settings, tech, branch):
    order = _order(tech, branch)
    assert order.pacs_url == ""
    settings.PACS_VIEWER_URL = "https://pacs.example/viewer?acc={accession}"
    assert order.pacs_url.endswith(order.number)


def test_views(client_for, branch):
    c = client_for("radiology_tech")
    order = _order(c.user, branch)
    assert c.get(reverse("radiology:worklist")).status_code == 200
    assert (
        c.get(reverse("radiology:worklist") + "?stage=schedule&modality=XR", HTTP_HX_TARGET="rad-worklist").status_code
        == 200
    )
    assert c.get(reverse("radiology:radorder_detail", args=[order.pk])).status_code == 200
    assert c.get(reverse("radiology:radorder_list") + "?exam__modality=XR").status_code == 200
    when = (timezone.localtime() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    c.post(reverse("radiology:action", args=[order.pk, "schedule"]), {"scheduled_at": when})
    c.post(reverse("radiology:action", args=[order.pk, "perform"]), {"study_uid": ""})
    c.post(
        reverse("radiology:upload_image", args=[order.pk]),
        {"files": [SimpleUploadedFile("a.png", PNG, content_type="image/png")]},
    )
    c.post(
        reverse("radiology:action", args=[order.pk, "report"]), {"findings": "Normal study.", "impression": "Normal"}
    )
    assert c.get(reverse("radiology:radorder_detail", args=[order.pk])).status_code == 200
    c.post(reverse("radiology:action", args=[order.pk, "verify"]))
    order.refresh_from_db()
    assert order.status == "verified" and order.images.count() == 1
    assert c.get(reverse("radiology:image", args=[order.images.get().pk])).status_code == 200
    assert c.get(reverse("radiology:report_pdf", args=[order.pk]))["Content-Type"] == "application/pdf"
    from django.test import Client

    assert Client().get(reverse("radiology:verify", args=[services.verification_token(order)])).status_code == 200


def test_new_request_form(client_for):
    c = client_for("doctor")
    patient = PatientFactory()
    assert c.get(reverse("radiology:order_new")).status_code == 200
    res = c.post(
        reverse("radiology:order_new"),
        {"patient": patient.pk, "priority": "routine", "exams": [RadExam.objects.get(code="MR-KNEE").pk]},
    )
    assert res.status_code == 302 and RadOrder.objects.filter(patient=patient).count() == 1


def test_other_branch_hidden(client_for, tech, branch, other_branch):
    order = _order(tech, branch)
    c = client_for("radiology_tech", branch_obj=other_branch)
    assert c.get(reverse("radiology:radorder_detail", args=[order.pk])).status_code == 404
