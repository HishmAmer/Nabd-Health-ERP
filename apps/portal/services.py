"""Patient portal sign-in: mobile plus ID number or birth date, then a one-time SMS code."""

import datetime as dt
import hashlib
import hmac
import secrets

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.patients.models import Patient

from .models import PortalCode, PortalLogin

SESSION_KEY = "portal_patient_id"
SEEN_KEY = "portal_last_seen"
PENDING_KEY = "portal_pending_code"
MAX_CODE_ATTEMPTS = 5


class RateLimited(Exception):
    pass


def _hash(code_id, code):
    key = settings.SECRET_KEY.encode()
    return hmac.new(key, f"{code_id}:{code}".encode(), hashlib.sha256).hexdigest()


def _normalise_mobile(mobile):
    digits = "".join(ch for ch in (mobile or "") if ch.isdigit())
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("966"):
        digits = "0" + digits[3:]
    elif len(digits) == 9 and digits.startswith("5"):
        digits = "0" + digits
    return digits


def _hit(key, limit, window=3600):
    """Counts a request; raises once the limit for the window is passed."""
    cache.add(key, 0, window)  # starts the window only if the counter does not exist yet
    if cache.incr(key) > limit:
        raise RateLimited(_("Too many attempts. Try again in an hour."))


def find_patient(mobile, identifier):
    mobile = _normalise_mobile(mobile)
    identifier = (identifier or "").strip()
    if not mobile or not identifier:
        return None
    candidates = Patient.objects.filter(merged_into__isnull=True).filter(
        Q(mobile=mobile) | Q(mobile="+966" + mobile[1:]) | Q(mobile="966" + mobile[1:])
    )
    birth = None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            birth = dt.datetime.strptime(identifier, fmt).date()
            break
        except ValueError:
            continue
    match = candidates.filter(date_of_birth=birth) if birth else candidates.filter(national_id=identifier)
    return match.first() if match.count() == 1 else None


def request_code(mobile, identifier, ip=None):
    """Returns the pending code row, or None when the details match nobody. Callers must not reveal which."""
    _hit(f"portal:otp:mobile:{_normalise_mobile(mobile)}", settings.PORTAL_OTP_MAX_PER_HOUR)
    if ip:
        _hit(f"portal:otp:ip:{ip}", settings.PORTAL_OTP_MAX_PER_HOUR * 4)
    patient = find_patient(mobile, identifier)
    if patient is None:
        return None
    PortalCode.objects.filter(patient=patient, used_at__isnull=True).update(used_at=timezone.now())
    code = f"{secrets.randbelow(10**6):06d}"
    row = PortalCode.objects.create(
        patient=patient,
        code_hash="",
        ip=ip,
        expires_at=timezone.now() + dt.timedelta(seconds=settings.PORTAL_OTP_TTL_SECONDS),
    )
    row.code_hash = _hash(row.pk, code)
    row.save(update_fields=["code_hash"])
    from apps.notifications.services import queue_message

    queue_message("sms", patient.mobile, "portal_otp", {"code": code}, patient.preferred_language or "ar")
    return row


def verify_code(code_id, code, ip=None):
    """Returns the patient on success, else None. Each code allows a few tries and works once."""
    if ip:
        _hit(f"portal:verify:ip:{ip}", settings.PORTAL_OTP_MAX_PER_HOUR * 6)
    row = PortalCode.objects.select_related("patient").filter(pk=code_id).first() if code_id else None
    if row is None or row.used_at or row.expires_at < timezone.now() or row.attempts >= MAX_CODE_ATTEMPTS:
        return None
    row.attempts += 1
    ok = hmac.compare_digest(row.code_hash, _hash(row.pk, (code or "").strip()))
    if ok:
        row.used_at = timezone.now()
    row.save(update_fields=["attempts", "used_at"])
    return row.patient if ok else None


def sign_in(request, patient):
    request.session.cycle_key()  # new session id at the privilege change
    request.session[SESSION_KEY] = patient.pk
    request.session[SEEN_KEY] = int(timezone.now().timestamp())
    request.session.pop(PENDING_KEY, None)
    PortalLogin.objects.create(
        patient=patient,
        ip=request.META.get("REMOTE_ADDR"),
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:255],
    )


def sign_out(request):
    for key in (SESSION_KEY, SEEN_KEY, PENDING_KEY):
        request.session.pop(key, None)


def current_patient(request):
    pk = request.session.get(SESSION_KEY)
    if not pk:
        return None
    now = int(timezone.now().timestamp())
    if now - request.session.get(SEEN_KEY, 0) > settings.PORTAL_SESSION_IDLE_MINUTES * 60:
        sign_out(request)
        return None
    request.session[SEEN_KEY] = now
    return Patient.objects.filter(pk=pk, merged_into__isnull=True).first()


def can_cancel(appt):
    limit = timezone.now() + dt.timedelta(hours=settings.PORTAL_CANCEL_HOURS)
    return appt.status in {"booked", "confirmed"} and appt.start > limit
