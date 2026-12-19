from django.db import models
from django.utils.translation import gettext_lazy as _


class ReportAccess(models.Model):
    """Permission anchor for dashboards and reports (no table)."""

    class Meta:
        managed = False
        default_permissions = ("view",)
        permissions = [("view_financial_reports", "Can view financial reports")]
        verbose_name = _("report")
        verbose_name_plural = _("reports")
