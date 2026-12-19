from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import RangeOperators
from django.db import models
from django.db.models import Func, Q
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BranchModel
from apps.core.numbering import NumberedMixin


class TsTzRange(Func):
    function = "TSTZRANGE"
    output_field = models.DateTimeField()


class DoctorSchedule(BranchModel):
    WEEKDAYS = [
        (0, _("Monday")),
        (1, _("Tuesday")),
        (2, _("Wednesday")),
        (3, _("Thursday")),
        (4, _("Friday")),
        (5, _("Saturday")),
        (6, _("Sunday")),
    ]
    doctor = models.ForeignKey(
        "hr.Doctor", verbose_name=_("doctor"), on_delete=models.CASCADE, related_name="schedules"
    )
    clinic = models.ForeignKey(
        "core.Clinic", verbose_name=_("clinic"), on_delete=models.CASCADE, related_name="schedules"
    )
    weekday = models.PositiveSmallIntegerField(_("day"), choices=WEEKDAYS)
    start_time = models.TimeField(_("from"))
    end_time = models.TimeField(_("to"))
    slot_minutes = models.PositiveSmallIntegerField(_("visit length (minutes)"), default=15)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("doctor schedule")
        verbose_name_plural = _("doctor schedules")
        ordering = ["doctor", "weekday", "start_time"]
        constraints = [
            models.CheckConstraint(condition=Q(end_time__gt=models.F("start_time")), name="schedule_end_after_start")
        ]

    def __str__(self):
        return f"{self.doctor} · {self.get_weekday_display()} {str(self.start_time)[:5]}-{str(self.end_time)[:5]}"


class DoctorLeave(BaseModel):
    doctor = models.ForeignKey("hr.Doctor", verbose_name=_("doctor"), on_delete=models.CASCADE, related_name="leaves")
    date_from = models.DateField(_("from"))
    date_to = models.DateField(_("to"))
    reason = models.CharField(_("reason"), max_length=200, blank=True)

    class Meta:
        verbose_name = _("doctor leave")
        verbose_name_plural = _("doctor leaves")
        ordering = ["-date_from"]

    def __str__(self):
        return f"{self.doctor} {self.date_from} → {self.date_to}"


class Appointment(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "appointment"
    STATUS = [
        ("booked", _("Booked")),
        ("confirmed", _("Confirmed")),
        ("arrived", _("Arrived")),
        ("in_consultation", _("In consultation")),
        ("finished", _("Finished")),
        ("no_show", _("No-show")),
        ("cancelled", _("Cancelled")),
    ]
    ACTIVE_STATUSES = ("booked", "confirmed", "arrived", "in_consultation")
    KINDS = [("scheduled", _("Scheduled")), ("walk_in", _("Walk-in"))]
    SOURCES = [("reception", _("Reception")), ("portal", _("Patient portal")), ("phone", _("Phone"))]

    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    patient = models.ForeignKey(
        "patients.Patient", verbose_name=_("patient"), on_delete=models.PROTECT, related_name="appointments"
    )
    doctor = models.ForeignKey(
        "hr.Doctor", verbose_name=_("doctor"), on_delete=models.PROTECT, related_name="appointments"
    )
    clinic = models.ForeignKey(
        "core.Clinic", verbose_name=_("clinic"), on_delete=models.PROTECT, related_name="appointments"
    )
    start = models.DateTimeField(_("start"), db_index=True)
    end = models.DateTimeField(_("end"))
    status = models.CharField(_("status"), max_length=16, choices=STATUS, default="booked", db_index=True)
    kind = models.CharField(_("type"), max_length=10, choices=KINDS, default="scheduled")
    source = models.CharField(_("source"), max_length=10, choices=SOURCES, default="reception")
    is_follow_up = models.BooleanField(_("follow-up"), default=False)
    queue_number = models.PositiveIntegerField(_("queue number"), null=True, blank=True)
    notes = models.CharField(_("notes"), max_length=255, blank=True)
    cancel_reason = models.CharField(_("cancellation reason"), max_length=200, blank=True)
    checked_in_at = models.DateTimeField(_("arrived at"), null=True, blank=True)
    called_at = models.DateTimeField(_("called at"), null=True, blank=True)
    started_at = models.DateTimeField(_("started at"), null=True, blank=True)
    finished_at = models.DateTimeField(_("finished at"), null=True, blank=True)
    reminder_24h_sent = models.BooleanField(default=False, editable=False)
    reminder_2h_sent = models.BooleanField(default=False, editable=False)

    class Meta:
        verbose_name = _("appointment")
        verbose_name_plural = _("appointments")
        ordering = ["start"]
        indexes = [models.Index(fields=["branch", "start"]), models.Index(fields=["doctor", "start"])]
        constraints = [
            models.CheckConstraint(condition=Q(end__gt=models.F("start")), name="appointment_end_after_start"),
            # Database-level guarantee: a doctor can never hold two overlapping scheduled bookings.
            ExclusionConstraint(
                name="no_doctor_double_booking",
                expressions=[(TsTzRange("start", "end"), RangeOperators.OVERLAPS), ("doctor", RangeOperators.EQUAL)],
                condition=Q(kind="scheduled", is_deleted=False) & ~Q(status__in=["cancelled", "no_show"]),
            ),
        ]

    def __str__(self):
        return f"{self.number} · {self.patient.display_name}"

    @property
    def waiting_minutes(self):
        if not self.checked_in_at:
            return None
        from django.utils import timezone

        end = self.started_at or timezone.now()
        return int((end - self.checked_in_at).total_seconds() // 60)
