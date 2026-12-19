from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel
from apps.core.numbering import NumberedMixin
from apps.core.validators import UploadValidator

mobile_validator = RegexValidator(r"^\+?[0-9]{8,15}$", _("Enter a valid mobile number (digits only)."))


class Patient(NumberedMixin, BaseModel):
    """Patients are shared master data across branches; visits, invoices etc. carry the branch."""

    NUMBER_DOC_TYPE = "patient"
    GENDERS = [("M", _("Male")), ("F", _("Female"))]
    BLOOD_TYPES = [(b, b) for b in ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-")]
    ID_TYPES = [
        ("national", _("National ID")),
        ("iqama", _("Residence permit")),
        ("passport", _("Passport")),
        ("other", _("Other")),
    ]

    mrn = models.CharField(_("file number"), max_length=30, unique=True, editable=False)
    name_ar = models.CharField(_("name (Arabic)"), max_length=200, db_index=True)
    name_en = models.CharField(_("name (English)"), max_length=200, blank=True)
    id_type = models.CharField(_("ID type"), max_length=10, choices=ID_TYPES, default="national")
    national_id = models.CharField(_("ID number"), max_length=30, null=True, blank=True, unique=True)
    date_of_birth = models.DateField(_("date of birth"))
    gender = models.CharField(_("gender"), max_length=1, choices=GENDERS)
    nationality = models.CharField(_("nationality"), max_length=60, blank=True)
    mobile = models.CharField(_("mobile"), max_length=20, validators=[mobile_validator], db_index=True)
    email = models.EmailField(_("email"), blank=True)
    address = models.CharField(_("address"), max_length=255, blank=True)
    blood_type = models.CharField(_("blood type"), max_length=3, choices=BLOOD_TYPES, blank=True)
    chronic_conditions = models.TextField(_("chronic conditions"), blank=True)
    emergency_name = models.CharField(_("emergency contact"), max_length=150, blank=True)
    emergency_phone = models.CharField(_("emergency phone"), max_length=20, blank=True)
    emergency_relation = models.CharField(_("relation"), max_length=50, blank=True)
    preferred_language = models.CharField(
        _("preferred language"), max_length=2, choices=settings.LANGUAGES, default="ar"
    )
    notes = models.TextField(_("notes"), blank=True)
    registered_branch = models.ForeignKey(
        "core.Branch",
        verbose_name=_("registered at"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    merged_into = models.ForeignKey(
        "self", null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="merged_from"
    )
    search_vector = SearchVectorField(null=True, editable=False)

    # NumberedMixin writes ``number``; patients use ``mrn``.
    @property
    def number(self):
        return self.mrn

    @number.setter
    def number(self, value):
        self.mrn = value

    class Meta:
        verbose_name = _("patient")
        verbose_name_plural = _("patients")
        ordering = ["-created_at"]
        indexes = [GinIndex(fields=["search_vector"], name="patient_search_gin")]

    def __str__(self):
        return f"{self.display_name} ({self.mrn})"

    @property
    def initials(self):
        """Shown on public verification pages instead of the full name."""
        parts = (self.name_en or self.name_ar or "").split()
        return " ".join(f"{p[0]}." for p in parts[:3])

    @property
    def display_name(self):
        if get_language() == "en" and self.name_en:
            return self.name_en
        return self.name_ar

    @property
    def age(self):
        if not self.date_of_birth:
            return None
        today = timezone.localdate()
        years = today.year - self.date_of_birth.year
        if (today.month, today.day) < (self.date_of_birth.month, self.date_of_birth.day):
            years -= 1
        return years

    @property
    def age_days(self):
        return (timezone.localdate() - self.date_of_birth).days if self.date_of_birth else None

    def save(self, *args, **kwargs):
        if not self.national_id:
            self.national_id = None
        super().save(*args, **kwargs)
        # 'simple' config: no stemming, which suits mixed Arabic/English names and numbers.
        Patient.all_objects.filter(pk=self.pk).update(
            search_vector=(
                SearchVector("name_ar", weight="A", config="simple")
                + SearchVector("name_en", weight="A", config="simple")
                + SearchVector("mrn", weight="B", config="simple")
                + SearchVector("mobile", weight="B", config="simple")
                + SearchVector("national_id", weight="B", config="simple")
            )
        )


class Allergy(BaseModel):
    KINDS = [("drug", _("Drug")), ("food", _("Food")), ("environment", _("Environmental")), ("other", _("Other"))]
    SEVERITY = [("mild", _("Mild")), ("moderate", _("Moderate")), ("severe", _("Severe"))]
    patient = models.ForeignKey(Patient, verbose_name=_("patient"), on_delete=models.CASCADE, related_name="allergies")
    kind = models.CharField(_("type"), max_length=12, choices=KINDS, default="drug")
    allergen = models.CharField(
        _("allergen"), max_length=120, help_text=_("For drugs use the generic name or class, e.g. Penicillin.")
    )
    reaction = models.CharField(_("reaction"), max_length=200, blank=True)
    severity = models.CharField(_("severity"), max_length=10, choices=SEVERITY, default="moderate")

    class Meta:
        verbose_name = _("allergy")
        verbose_name_plural = _("allergies")
        ordering = ["allergen"]

    def __str__(self):
        return self.allergen


class PatientAttachment(BaseModel):
    CATEGORIES = [
        ("id", _("ID document")),
        ("report", _("Medical report")),
        ("image", _("Image")),
        ("insurance", _("Insurance card")),
        ("consent", _("Consent form")),
        ("other", _("Other")),
    ]
    patient = models.ForeignKey(
        Patient, verbose_name=_("patient"), on_delete=models.CASCADE, related_name="attachments"
    )
    category = models.CharField(_("category"), max_length=12, choices=CATEGORIES)
    title = models.CharField(_("title"), max_length=150)
    file = models.FileField(_("file"), upload_to="patients/%Y/%m/", validators=[UploadValidator()])
    notes = models.CharField(_("notes"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("attachment")
        verbose_name_plural = _("attachments")
        ordering = ["-created_at"]

    def __str__(self):
        return self.title
