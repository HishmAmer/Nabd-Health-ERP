from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from . import signals
from .models import RadImage, RadOrder

VERIFY_SALT = "nabd.rad.verify"


@transaction.atomic
def create_rad_orders(
    *, patient, user, exams, visit=None, doctor=None, priority="routine", clinical_info="", branch=None
):
    exams = list(exams)
    if not exams:
        raise ValidationError(_("Choose at least one exam."))
    if visit is not None:
        if visit.is_locked:
            raise ValidationError(_("This visit is signed. Order from a new visit."))
        doctor = doctor or visit.doctor
        branch = branch or visit.branch
    branch = branch or user.branch or patient.registered_branch
    orders = []
    for exam in exams:
        order = RadOrder.objects.create(
            branch=branch,
            patient=patient,
            visit=visit,
            doctor=doctor,
            exam=exam,
            priority=priority,
            clinical_info=clinical_info,
            price=exam.price,
        )
        orders.append(order)
    for order in orders:
        transaction.on_commit(lambda o=order: signals.rad_order_created.send(RadOrder, order=o))
    return orders


def schedule(order, user, when):
    if order.status not in ("ordered", "scheduled"):
        raise ValidationError(_("This exam can no longer be rescheduled."))
    if when is None:
        raise ValidationError(_("Choose a date and time."))
    order.status, order.scheduled_at = "scheduled", when
    order.save(update_fields=["status", "scheduled_at", "updated_at"])
    return order


def mark_performed(order, user, study_uid=""):
    if order.status not in ("ordered", "scheduled"):
        raise ValidationError(_("This exam was already performed."))
    order.status, order.performed_at, order.technician = "performed", timezone.now(), user
    order.study_uid = study_uid.strip() or order.study_uid
    order.save(update_fields=["status", "performed_at", "technician", "study_uid", "updated_at"])
    return order


def save_report(order, user, findings, impression):
    if order.status not in ("performed", "reported"):
        raise ValidationError(_("Mark the exam as performed before reporting."))
    if not user.has_perm("radiology.change_radorder"):
        raise PermissionDenied
    if not (findings or "").strip():
        raise ValidationError(_("Write the findings."))
    order.findings, order.impression = findings.strip(), (impression or "").strip()
    order.status, order.reported_at, order.reported_by = "reported", timezone.now(), user
    order.save(update_fields=["findings", "impression", "status", "reported_at", "reported_by", "updated_at"])
    return order


@transaction.atomic
def verify_report(order, user):
    if not user.has_perm("radiology.approve_radorder"):
        raise PermissionDenied
    if order.status != "reported":
        raise ValidationError(_("Only a written report can be verified."))
    order.status, order.verified_at, order.verified_by = "verified", timezone.now(), user
    order.save(update_fields=["status", "verified_at", "verified_by", "updated_at"])
    transaction.on_commit(lambda: _after_verify(order))
    return order


def _after_verify(order):
    from apps.notifications.services import notify_patient, notify_user

    notify_patient(
        order.patient, "radiology_report_ready", {"number": order.number, "patient": order.patient.display_name}
    )
    doctor_user = getattr(order.doctor, "user", None) if order.doctor else None
    if doctor_user:
        notify_user(
            doctor_user,
            _("Imaging report ready · %(patient)s") % {"patient": order.patient.display_name},
            str(order.exam),
            reverse("radiology:radorder_detail", args=[order.pk]),
        )


def cancel_order(order, user, reason=""):
    if order.status not in ("ordered", "scheduled"):
        raise ValidationError(_("Performed exams cannot be cancelled."))
    order.status, order.cancel_reason = "cancelled", reason[:200]
    order.save(update_fields=["status", "cancel_reason", "updated_at"])
    transaction.on_commit(lambda: signals.rad_order_cancelled.send(RadOrder, order=order))
    return order


def add_image(order, user, file, caption=""):
    if order.status in ("ordered", "cancelled"):
        raise ValidationError(_("Images can be added once the exam is scheduled or performed."))
    image = RadImage(order=order, file=file, caption=caption[:120], uploaded_by=user)
    image.full_clean(exclude=["order", "uploaded_by"])
    image.save()
    return image


def verification_token(order):
    return signing.dumps({"o": order.pk, "n": order.number}, salt=VERIFY_SALT)


def order_from_token(token):
    try:
        data = signing.loads(token, salt=VERIFY_SALT)
    except signing.BadSignature:
        return None
    return RadOrder.objects.filter(pk=data.get("o"), number=data.get("n"), status="verified").first()
