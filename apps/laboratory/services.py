from decimal import Decimal, InvalidOperation

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from . import signals
from .models import LabOrder, LabOrderItem, LabPanel, LabTest
from .selectors import flag_for, reference_range_for

VERIFY_SALT = "nabd.lab.verify"
TRANSITIONS = {
    "collect": ({"ordered"}, "collected"),
    "receive": ({"collected"}, "received"),
}


@transaction.atomic
def create_lab_order(
    *,
    patient,
    user,
    tests=(),
    panels=(),
    visit=None,
    doctor=None,
    priority="routine",
    notes="",
    branch=None,
    fasting=False,
    external_doctor="",
):
    tests = list(tests)
    panels = list(panels)
    if not tests and not panels:
        raise ValidationError(_("Choose at least one test or panel."))
    if visit is not None:
        if visit.is_locked:
            raise ValidationError(_("This visit is signed. Order from a new visit."))
        doctor = doctor or visit.doctor
        branch = branch or visit.branch
    order = LabOrder.objects.create(
        branch=branch or user.branch or patient.registered_branch,
        patient=patient,
        visit=visit,
        doctor=doctor,
        priority=priority,
        clinical_notes=notes,
        fasting=fasting,
        external_doctor=external_doctor,
    )
    seen = set()
    items = []
    for panel in panels:
        panel_tests = [t for t in panel.tests.filter(is_active=True) if t.pk not in seen]
        # A priced panel bills as one line on its first test; the rest of the panel is free.
        for index, test in enumerate(panel_tests):
            seen.add(test.pk)
            price = (panel.price if index == 0 else Decimal("0")) if panel.price else test.price
            items.append(LabOrderItem(order=order, test=test, panel=panel, price=price))
    for test in tests:
        if test.pk not in seen:
            seen.add(test.pk)
            items.append(LabOrderItem(order=order, test=test, price=test.price))
    LabOrderItem.objects.bulk_create(items)
    transaction.on_commit(lambda: signals.lab_order_created.send(LabOrder, order=order, items=order.items.all()))
    return order


def advance(order, user, action):
    allowed, target = TRANSITIONS[action]
    if order.status not in allowed:
        raise ValidationError(_("This step is not available for the order's current status."))
    now = timezone.now()
    order.status = target
    fields = ["status", "updated_at"]
    if action == "collect":
        order.collected_at, order.collected_by = now, user
        fields += ["collected_at", "collected_by"]
    elif action == "receive":
        order.received_at = now
        fields += ["received_at"]
    order.save(update_fields=fields)
    return order


def parse_result(test: LabTest, raw: str):
    """Returns (display value, numeric value or None, flag for non-numeric results)."""
    raw = (raw or "").strip()
    if not raw:
        return "", None, ""
    if test.result_type == "numeric":
        try:
            number = Decimal(raw.replace(",", ".").replace("٫", "."))
        except InvalidOperation as exc:
            raise ValidationError(_("%(test)s: enter a number.") % {"test": test.code}) from exc
        return f"{number:.{test.decimals}f}", number, None
    if test.result_type == "choice":
        if test.choice_list and raw not in test.choice_list:
            raise ValidationError(_("%(test)s: choose one of the listed answers.") % {"test": test.code})
        abnormal = bool(test.normal_choice) and raw != test.normal_choice
        return raw, None, "A" if abnormal else ""
    return raw, None, ""


@transaction.atomic
def enter_results(order, user, values: dict, comments: dict | None = None):
    """``values`` maps item id to the raw result text; blank values leave the item pending."""
    if order.status not in ("received", "in_progress", "resulted"):
        raise ValidationError(_("Receive the sample before entering results."))
    comments = comments or {}
    patient = order.patient
    errors, critical = [], []
    now = timezone.now()
    items = list(order.items.select_related("test").prefetch_related("test__ranges").exclude(status="cancelled"))
    for item in items:
        if item.pk not in values and item.pk not in comments:
            continue
        try:
            display, number, text_flag = parse_result(item.test, values.get(item.pk, item.value))
        except ValidationError as exc:
            errors.extend(exc.messages)
            continue
        rng = reference_range_for(item.test, patient)
        old_flag = item.flag
        item.value, item.numeric_value = display, number
        item.flag = flag_for(number, rng) if number is not None else (text_flag or "")
        item.unit = item.test.unit
        item.reference = rng.display if rng else (item.test.normal_choice or "")
        item.comment = comments.get(item.pk, item.comment)[:255]
        if display:
            item.status, item.resulted_at, item.resulted_by = "resulted", now, user
            if item.is_critical and old_flag != item.flag:
                critical.append(item)
        else:
            item.status, item.resulted_at, item.resulted_by = "pending", None, None
        item.save()
    if errors:
        raise ValidationError(errors)
    pending = [i for i in items if i.status == "pending"]
    order.status = "resulted" if not pending else "in_progress"
    order.save(update_fields=["status", "updated_at"])
    if critical:
        transaction.on_commit(lambda: alert_critical(order, critical))
    return order


def alert_critical(order, items):
    from apps.notifications.services import notify_user, notify_users_with_perm

    title = _("Critical lab value · %(patient)s") % {"patient": order.patient.display_name}
    body = "، ".join(f"{i.test.code} {i.value} {i.unit}".strip() for i in items)
    url = reverse("laboratory:laborder_detail", args=[order.pk])
    doctor_user = getattr(order.doctor, "user", None) if order.doctor else None
    if doctor_user:
        notify_user(doctor_user, title, body, url, level="danger")
    notify_users_with_perm("laboratory.approve_laborder", title, body, url, level="danger", branch=order.branch)


@transaction.atomic
def verify_order(order, user):
    if not user.has_perm("laboratory.approve_laborder"):
        raise PermissionDenied
    if order.status != "resulted":
        raise ValidationError(_("Enter every result before verifying."))
    order.status, order.verified_at, order.verified_by = "verified", timezone.now(), user
    order.save(update_fields=["status", "verified_at", "verified_by", "updated_at"])
    order.items.filter(status="resulted").update(status="verified")
    transaction.on_commit(lambda: _after_verify(order))
    return order


def _after_verify(order):
    from apps.notifications.services import notify_patient, notify_user

    notify_patient(order.patient, "lab_result_ready", {"number": order.number, "patient": order.patient.display_name})
    doctor_user = getattr(order.doctor, "user", None) if order.doctor else None
    if doctor_user:
        notify_user(
            doctor_user,
            _("Lab results ready · %(patient)s") % {"patient": order.patient.display_name},
            order.number,
            reverse("laboratory:laborder_detail", args=[order.pk]),
        )
    signals.lab_order_verified.send(LabOrder, order=order, items=order.items.all())


@transaction.atomic
def unverify_order(order, user, reason):
    """Reopens a verified report for correction; the reason stays in the audit log."""
    if not user.has_perm("laboratory.approve_laborder"):
        raise PermissionDenied
    if order.status != "verified":
        raise ValidationError(_("Only verified reports can be reopened."))
    if not (reason or "").strip():
        raise ValidationError(_("Give a reason for reopening the report."))
    order.status, order.verified_at, order.verified_by = "resulted", None, None
    order.clinical_notes = (order.clinical_notes + "\n" if order.clinical_notes else "") + _("Reopened: %s") % reason
    order.save(update_fields=["status", "verified_at", "verified_by", "clinical_notes", "updated_at"])
    order.items.filter(status="verified").update(status="resulted")
    return order


@transaction.atomic
def cancel_order(order, user, reason=""):
    if order.status in ("verified", "cancelled"):
        raise ValidationError(_("This order can no longer be cancelled."))
    if order.items.filter(status__in=["resulted", "verified"]).exists():
        raise ValidationError(_("Results were already entered for this order."))
    order.status, order.cancel_reason = "cancelled", reason[:200]
    order.save(update_fields=["status", "cancel_reason", "updated_at"])
    order.items.update(status="cancelled")
    transaction.on_commit(lambda: signals.lab_order_cancelled.send(LabOrder, order=order, items=order.items.all()))
    return order


def verification_token(order):
    return signing.dumps({"o": order.pk, "n": order.number}, salt=VERIFY_SALT)


def order_from_token(token):
    try:
        data = signing.loads(token, salt=VERIFY_SALT)
    except signing.BadSignature:
        return None
    return LabOrder.objects.filter(pk=data.get("o"), number=data.get("n"), status="verified").first()


def panel_choices():
    return LabPanel.objects.filter(is_active=True).prefetch_related("tests")
