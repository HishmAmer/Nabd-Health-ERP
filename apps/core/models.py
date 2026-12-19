from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from .context import get_current_user


class SoftDeleteQuerySet(models.QuerySet):
    def delete(self):
        return self.update(is_deleted=True, deleted_at=timezone.now())

    def hard_delete(self):
        return super().delete()

    def for_branch(self, branch):
        """Restrict to one branch; ``None`` means the caller may see all branches."""
        if branch is None or not hasattr(self.model, "branch_id"):
            return self
        return self.filter(branch=branch)


class SoftDeleteManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class AllObjectsManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    pass


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(_("created at"), auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="+"
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        user = get_current_user()
        if user is not None:
            if self._state.adding and not self.created_by_id:
                self.created_by = user
            self.updated_by = user
        super().save(*args, **kwargs)


class BaseModel(TimeStampedModel):
    """Medical and financial records are never hard-deleted."""

    is_deleted = models.BooleanField(default=False, editable=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    class Meta:
        abstract = True

    def delete(self, using=None, keep_parents=False):
        self.is_deleted = True
        self.deleted_at = timezone.now()
        self.save(update_fields=["is_deleted", "deleted_at", "updated_at"])

    def hard_delete(self):
        return super().delete()


class BilingualNameMixin(models.Model):
    name_ar = models.CharField(_("name (Arabic)"), max_length=200)
    name_en = models.CharField(_("name (English)"), max_length=200, blank=True)

    class Meta:
        abstract = True

    @property
    def name(self):
        if get_language() == "en" and self.name_en:
            return self.name_en
        return self.name_ar or self.name_en

    def __str__(self):
        return self.name


class Branch(BilingualNameMixin, BaseModel):
    code = models.CharField(_("code"), max_length=10, unique=True)
    address = models.CharField(_("address"), max_length=255, blank=True)
    phone = models.CharField(_("phone"), max_length=30, blank=True)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("branch")
        verbose_name_plural = _("branches")
        ordering = ["code"]


class BranchModel(BaseModel):
    branch = models.ForeignKey(Branch, verbose_name=_("branch"), on_delete=models.PROTECT, related_name="+")

    class Meta:
        abstract = True


class ClinicSettings(models.Model):
    name_ar = models.CharField(_("name (Arabic)"), max_length=200, default="مجمع نبض الطبي")
    name_en = models.CharField(_("name (English)"), max_length=200, default="Nabd Medical Complex")
    logo = models.ImageField(_("logo"), upload_to="settings/", blank=True)
    tax_number = models.CharField(_("VAT number"), max_length=30, blank=True)
    commercial_registration = models.CharField(_("commercial registration"), max_length=30, blank=True)
    address = models.CharField(_("address"), max_length=255, blank=True)
    phone = models.CharField(_("phone"), max_length=30, blank=True)
    email = models.EmailField(_("email"), blank=True)
    currency = models.CharField(_("currency"), max_length=3, default="SAR")
    vat_rate = models.DecimalField(
        _("VAT rate %"),
        max_digits=5,
        decimal_places=2,
        default=15,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    work_start = models.TimeField(_("working hours start"), default="08:00")
    work_end = models.TimeField(_("working hours end"), default="22:00")
    e_invoicing_enabled = models.BooleanField(_("e-invoicing QR enabled"), default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("complex settings")
        verbose_name_plural = _("complex settings")

    def __str__(self):
        return str(self.name)

    @property
    def name(self):
        return self.name_en if get_language() == "en" and self.name_en else self.name_ar

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class Specialty(BilingualNameMixin, BaseModel):
    code = models.SlugField(_("code"), max_length=30, unique=True)

    class Meta:
        verbose_name = _("specialty")
        verbose_name_plural = _("specialties")
        ordering = ["name_ar"]


class Clinic(BilingualNameMixin, BranchModel):
    code = models.CharField(_("code"), max_length=20)
    specialty = models.ForeignKey(
        Specialty, verbose_name=_("specialty"), on_delete=models.PROTECT, related_name="clinics"
    )
    room = models.CharField(_("room"), max_length=30, blank=True)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        verbose_name = _("clinic")
        verbose_name_plural = _("clinics")
        ordering = ["branch", "code"]
        constraints = [models.UniqueConstraint(fields=["branch", "code"], name="uniq_clinic_code_per_branch")]


class NumberSequence(models.Model):
    doc_type = models.CharField(_("document type"), max_length=40, unique=True)
    prefix = models.CharField(_("prefix"), max_length=10)
    pattern = models.CharField(
        _("pattern"),
        max_length=60,
        default="{prefix}-{year}-{seq}",
        help_text=_("Placeholders: {prefix}, {year}, {month}, {branch}, {seq}"),
    )
    padding = models.PositiveSmallIntegerField(_("padding"), default=6)
    reset_yearly = models.BooleanField(_("reset every year"), default=True)
    current_year = models.PositiveIntegerField(default=0)
    last_value = models.PositiveIntegerField(_("last value"), default=0)

    class Meta:
        verbose_name = _("number sequence")
        verbose_name_plural = _("number sequences")
        ordering = ["doc_type"]

    def __str__(self):
        return f"{self.doc_type} ({self.prefix})"


class ImportJob(TimeStampedModel):
    KINDS = [("patients", _("Patients")), ("items", _("Items")), ("prices", _("Service prices"))]
    kind = models.CharField(_("type"), max_length=20, choices=KINDS)
    file = models.FileField(_("file"), upload_to="imports/")
    status = models.CharField(_("status"), max_length=20, default="pending")
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    errors = models.JSONField(default=list, blank=True)

    class Meta:
        verbose_name = _("data import")
        verbose_name_plural = _("data imports")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} #{self.pk}"
