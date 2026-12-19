from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class RadiologyConfig(AppConfig):
    name = "apps.radiology"
    label = "radiology"
    verbose_name = _("Radiology")
