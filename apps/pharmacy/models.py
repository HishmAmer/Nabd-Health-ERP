from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel


class DrugInteraction(BaseModel):
    """Interactions are recorded between generic names so every brand of a drug is covered."""

    SEVERITY = [
        ("minor", _("Minor")),
        ("moderate", _("Moderate")),
        ("major", _("Major")),
        ("contraindicated", _("Contraindicated")),
    ]
    drug_a = models.CharField(_("generic A"), max_length=150, db_index=True)
    drug_b = models.CharField(_("generic B"), max_length=150, db_index=True)
    severity = models.CharField(_("severity"), max_length=16, choices=SEVERITY, default="moderate")
    description = models.TextField(_("effect and advice"))

    class Meta:
        verbose_name = _("drug interaction")
        verbose_name_plural = _("drug interactions")
        ordering = ["drug_a", "drug_b"]

    def __str__(self):
        return f"{self.drug_a} ↔ {self.drug_b}"

    def save(self, *args, **kwargs):
        self.drug_a, self.drug_b = sorted([self.drug_a.strip().lower(), self.drug_b.strip().lower()])
        super().save(*args, **kwargs)
