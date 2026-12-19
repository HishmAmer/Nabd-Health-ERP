from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel, BilingualNameMixin, BranchModel
from apps.core.numbering import NumberedMixin
from apps.core.validators import IMAGES, UploadValidator

MODALITIES = [
    ("XR", _("X-ray")),
    ("US", _("Ultrasound")),
    ("CT", _("CT")),
    ("MR", _("MRI")),
    ("MG", _("Mammography")),
    ("FL", _("Fluoroscopy")),
    ("DX", _("Bone densitometry")),
    ("ECG", _("ECG / echo")),
]


class RadExam(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=20, unique=True)
    modality = models.CharField(_("modality"), max_length=4, choices=MODALITIES, default="XR")
    body_part = models.CharField(_("body part"), max_length=60, blank=True)
    price = models.DecimalField(_("price"), max_digits=12, decimal_places=2, default=Decimal("0"))
    duration_minutes = models.PositiveSmallIntegerField(_("duration (minutes)"), default=15)
    preparation = models.TextField(_("patient preparation"), blank=True)
    contrast = models.BooleanField(_("uses contrast"), default=False)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("imaging exam")
        verbose_name_plural = _("imaging exams")
        ordering = ["modality", "code"]

    def __str__(self):
        return f"{self.code} · {self.name}"


class ReportTemplate(BaseModel):
    name = models.CharField(_("name"), max_length=120)
    modality = models.CharField(_("modality"), max_length=4, choices=MODALITIES, blank=True)
    exam = models.ForeignKey(
        RadExam, verbose_name=_("exam"), null=True, blank=True, on_delete=models.CASCADE, related_name="templates"
    )
    findings = models.TextField(_("findings"))
    impression = models.TextField(_("impression"), blank=True)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("report template")
        verbose_name_plural = _("report templates")
        ordering = ["modality", "name"]

    def __str__(self):
        return self.name


class RadOrder(NumberedMixin, BranchModel):
    NUMBER_DOC_TYPE = "rad_order"
    PRIORITY = [("routine", _("Routine")), ("urgent", _("Urgent")), ("stat", _("STAT"))]
    STATUS = [
        ("ordered", _("Ordered")),
        ("scheduled", _("Scheduled")),
        ("performed", _("Performed")),
        ("reported", _("Reported")),
        ("verified", _("Verified")),
        ("cancelled", _("Cancelled")),
    ]

    number = models.CharField(_("accession number"), max_length=30, unique=True, editable=False)
    patient = models.ForeignKey(
        "patients.Patient", verbose_name=_("patient"), on_delete=models.PROTECT, related_name="rad_orders"
    )
    visit = models.ForeignKey(
        "emr.Visit", verbose_name=_("visit"), null=True, blank=True, on_delete=models.PROTECT, related_name="rad_orders"
    )
    doctor = models.ForeignKey(
        "hr.Doctor",
        verbose_name=_("ordering doctor"),
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rad_orders",
    )
    exam = models.ForeignKey(RadExam, verbose_name=_("exam"), on_delete=models.PROTECT, related_name="orders")
    priority = models.CharField(_("priority"), max_length=8, choices=PRIORITY, default="routine")
    status = models.CharField(_("status"), max_length=10, choices=STATUS, default="ordered", db_index=True)
    clinical_info = models.TextField(_("clinical information"), blank=True)
    price = models.DecimalField(_("price"), max_digits=12, decimal_places=2, default=Decimal("0"))
    scheduled_at = models.DateTimeField(_("scheduled for"), null=True, blank=True)
    performed_at = models.DateTimeField(_("performed at"), null=True, blank=True)
    technician = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("technician"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    findings = models.TextField(_("findings"), blank=True)
    impression = models.TextField(_("impression"), blank=True)
    reported_at = models.DateTimeField(_("reported at"), null=True, blank=True)
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("reported by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    verified_at = models.DateTimeField(_("verified at"), null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("verified by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    study_uid = models.CharField(_("PACS study UID"), max_length=128, blank=True)
    cancel_reason = models.CharField(_("cancellation reason"), max_length=200, blank=True)

    class Meta:
        verbose_name = _("imaging order")
        verbose_name_plural = _("imaging orders")
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["branch", "status", "created_at"])]

    def __str__(self):
        return f"{self.number} · {self.exam}"

    @property
    def pacs_url(self):
        pattern = getattr(settings, "PACS_VIEWER_URL", "")
        if not pattern or not (self.study_uid or self.number):
            return ""
        return pattern.format(study_uid=self.study_uid, accession=self.number)


def image_path(instance, filename):
    return f"radiology/{instance.order.patient_id}/{instance.order.number}/{filename}"


class RadImage(models.Model):
    order = models.ForeignKey(RadOrder, on_delete=models.CASCADE, related_name="images")
    file = models.FileField(_("image"), upload_to=image_path, validators=[UploadValidator(IMAGES)])
    caption = models.CharField(_("caption"), max_length=120, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        verbose_name = _("image")
        verbose_name_plural = _("images")
        ordering = ["uploaded_at"]

    def __str__(self):
        return self.caption or self.file.name.rsplit("/", 1)[-1]

    @property
    def is_image(self):
        return self.file.name.lower().rsplit(".", 1)[-1] in {"jpg", "jpeg", "png", "webp", "gif"}
