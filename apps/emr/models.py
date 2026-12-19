from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BranchModel
from apps.core.numbering import NumberedMixin


class ICD10Code(models.Model):
    code = models.CharField(_("code"), max_length=10, unique=True)
    title_en = models.CharField(_("title (English)"), max_length=255)
    title_ar = models.CharField(_("title (Arabic)"), max_length=255, blank=True)
    chapter = models.CharField(_("chapter"), max_length=10, blank=True)

    class Meta:
        verbose_name = _("ICD-10 code")
        verbose_name_plural = _("ICD-10 codes")
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} · {self.title}"

    @property
    def title(self):
        return self.title_ar if get_language() == "ar" and self.title_ar else self.title_en


class NoteTemplate(BaseModel):
    specialty = models.ForeignKey(
        "core.Specialty", verbose_name=_("specialty"), on_delete=models.CASCADE, related_name="note_templates"
    )
    name = models.CharField(_("name"), max_length=120)
    history = models.TextField(_("history template"), blank=True)
    examination = models.TextField(_("examination template"), blank=True)
    plan = models.TextField(_("plan template"), blank=True)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("note template")
        verbose_name_plural = _("note templates")
        ordering = ["specialty", "name"]

    def __str__(self):
        return f"{self.specialty} · {self.name}"


class Visit(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "visit"
    STATUS = [("open", _("Open")), ("signed", _("Signed"))]

    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    patient = models.ForeignKey(
        "patients.Patient", verbose_name=_("patient"), on_delete=models.PROTECT, related_name="visits"
    )
    doctor = models.ForeignKey("hr.Doctor", verbose_name=_("doctor"), on_delete=models.PROTECT, related_name="visits")
    clinic = models.ForeignKey("core.Clinic", verbose_name=_("clinic"), on_delete=models.PROTECT, related_name="visits")
    appointment = models.OneToOneField(
        "appointments.Appointment",
        verbose_name=_("appointment"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="visit",
    )
    status = models.CharField(_("status"), max_length=8, choices=STATUS, default="open", db_index=True)
    started_at = models.DateTimeField(_("started at"), auto_now_add=True, db_index=True)
    signed_at = models.DateTimeField(_("signed at"), null=True, blank=True)
    signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    template = models.ForeignKey(
        NoteTemplate, verbose_name=_("note template"), null=True, blank=True, on_delete=models.SET_NULL
    )
    chief_complaint = models.CharField(_("chief complaint"), max_length=255, blank=True)
    history = models.TextField(_("history of present illness"), blank=True)
    examination = models.TextField(_("examination"), blank=True)
    assessment = models.TextField(_("assessment"), blank=True)
    plan = models.TextField(_("plan"), blank=True)
    follow_up_date = models.DateField(_("follow-up date"), null=True, blank=True)

    bp_systolic = models.PositiveSmallIntegerField(_("systolic BP"), null=True, blank=True)
    bp_diastolic = models.PositiveSmallIntegerField(_("diastolic BP"), null=True, blank=True)
    pulse = models.PositiveSmallIntegerField(_("pulse (bpm)"), null=True, blank=True)
    temperature = models.DecimalField(_("temperature (°C)"), max_digits=4, decimal_places=1, null=True, blank=True)
    weight = models.DecimalField(_("weight (kg)"), max_digits=5, decimal_places=1, null=True, blank=True)
    height = models.DecimalField(_("height (cm)"), max_digits=5, decimal_places=1, null=True, blank=True)
    bmi = models.DecimalField(_("BMI"), max_digits=5, decimal_places=1, null=True, blank=True, editable=False)
    spo2 = models.PositiveSmallIntegerField(_("SpO₂ (%)"), null=True, blank=True)
    respiratory_rate = models.PositiveSmallIntegerField(_("respiratory rate"), null=True, blank=True)

    class Meta:
        verbose_name = _("visit")
        verbose_name_plural = _("visits")
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["patient", "started_at"]), models.Index(fields=["doctor", "status"])]

    def __str__(self):
        return f"{self.number} · {self.patient.display_name}"

    @property
    def is_locked(self):
        return self.status == "signed"

    @property
    def blood_pressure(self):
        if self.bp_systolic and self.bp_diastolic:
            return f"{self.bp_systolic}/{self.bp_diastolic}"
        return None

    def compute_bmi(self):
        if self.weight and self.height:
            meters = Decimal(self.height) / 100
            return (Decimal(self.weight) / (meters * meters)).quantize(Decimal("0.1"))
        return None

    def save(self, *args, **kwargs):
        self.bmi = self.compute_bmi()
        super().save(*args, **kwargs)


class Diagnosis(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="diagnoses")
    code = models.ForeignKey(ICD10Code, verbose_name=_("ICD-10"), on_delete=models.PROTECT)
    is_primary = models.BooleanField(_("primary"), default=False)
    notes = models.CharField(_("notes"), max_length=200, blank=True)

    class Meta:
        verbose_name = _("diagnosis")
        verbose_name_plural = _("diagnoses")
        ordering = ["-is_primary", "id"]
        constraints = [models.UniqueConstraint(fields=["visit", "code"], name="uniq_visit_diagnosis")]

    def __str__(self):
        return str(self.code)


class Addendum(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="addenda")
    text = models.TextField(_("text"))
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(_("time"), auto_now_add=True)

    class Meta:
        verbose_name = _("addendum")
        verbose_name_plural = _("addenda")
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.visit.number} +"


class Prescription(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "prescription"
    STATUS = [
        ("active", _("Active")),
        ("partially_dispensed", _("Partially dispensed")),
        ("dispensed", _("Dispensed")),
        ("cancelled", _("Cancelled")),
    ]
    number = models.CharField(_("number"), max_length=30, unique=True, editable=False)
    visit = models.ForeignKey(Visit, verbose_name=_("visit"), on_delete=models.PROTECT, related_name="prescriptions")
    patient = models.ForeignKey(
        "patients.Patient", verbose_name=_("patient"), on_delete=models.PROTECT, related_name="prescriptions"
    )
    doctor = models.ForeignKey(
        "hr.Doctor", verbose_name=_("doctor"), on_delete=models.PROTECT, related_name="prescriptions"
    )
    status = models.CharField(_("status"), max_length=20, choices=STATUS, default="active", db_index=True)
    notes = models.CharField(_("notes"), max_length=255, blank=True)
    override_reason = models.CharField(_("reason for overriding warnings"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("prescription")
        verbose_name_plural = _("prescriptions")
        ordering = ["-created_at"]

    def __str__(self):
        return self.number


class PrescriptionItem(models.Model):
    FREQUENCIES = [
        ("od", _("Once daily")),
        ("bid", _("Twice daily")),
        ("tid", _("Three times daily")),
        ("qid", _("Four times daily")),
        ("q8h", _("Every 8 hours")),
        ("q6h", _("Every 6 hours")),
        ("hs", _("At bedtime")),
        ("prn", _("When needed")),
        ("stat", _("Once now")),
    ]
    PER_DAY = {"od": 1, "bid": 2, "tid": 3, "qid": 4, "q8h": 3, "q6h": 4, "hs": 1, "prn": 1, "stat": 1}
    ROUTES = [
        ("oral", _("Oral")),
        ("iv", _("Intravenous")),
        ("im", _("Intramuscular")),
        ("topical", _("Topical")),
        ("inhaled", _("Inhaled")),
        ("eye", _("Eye")),
        ("ear", _("Ear")),
        ("nasal", _("Nasal")),
        ("rectal", _("Rectal")),
        ("sc", _("Subcutaneous")),
    ]

    prescription = models.ForeignKey(Prescription, on_delete=models.CASCADE, related_name="items")
    item = models.ForeignKey(
        "inventory.Item", verbose_name=_("drug"), on_delete=models.PROTECT, related_name="prescribed"
    )
    dose = models.CharField(_("dose"), max_length=60)
    frequency = models.CharField(_("frequency"), max_length=6, choices=FREQUENCIES, default="bid")
    route = models.CharField(_("route"), max_length=10, choices=ROUTES, default="oral")
    duration_days = models.PositiveSmallIntegerField(_("days"), default=5)
    quantity = models.DecimalField(_("quantity"), max_digits=10, decimal_places=2)
    instructions = models.CharField(_("instructions"), max_length=255, blank=True)
    dispensed_quantity = models.DecimalField(_("dispensed"), max_digits=10, decimal_places=2, default=0)

    class Meta:
        verbose_name = _("prescription item")
        verbose_name_plural = _("prescription items")

    def __str__(self):
        return f"{self.item} {self.dose}"

    @property
    def remaining_quantity(self):
        return max(self.quantity - self.dispensed_quantity, 0)


class Referral(BaseModel):
    URGENCY = [("routine", _("Routine")), ("urgent", _("Urgent"))]
    STATUS = [
        ("pending", _("Pending")),
        ("booked", _("Booked")),
        ("completed", _("Completed")),
        ("cancelled", _("Cancelled")),
    ]
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="referrals")
    patient = models.ForeignKey("patients.Patient", on_delete=models.PROTECT, related_name="referrals")
    to_clinic = models.ForeignKey(
        "core.Clinic", verbose_name=_("to clinic"), on_delete=models.PROTECT, related_name="+"
    )
    to_doctor = models.ForeignKey(
        "hr.Doctor", verbose_name=_("to doctor"), null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.TextField(_("reason"))
    urgency = models.CharField(_("urgency"), max_length=8, choices=URGENCY, default="routine")
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="pending")

    class Meta:
        verbose_name = _("referral")
        verbose_name_plural = _("referrals")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.patient.display_name} → {self.to_clinic}"
