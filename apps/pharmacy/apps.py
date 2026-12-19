from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class PharmacyConfig(AppConfig):
    name = "apps.pharmacy"
    label = "pharmacy"
    verbose_name = _("Pharmacy")
