from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class EmrConfig(AppConfig):
    name = "apps.emr"
    label = "emr"
    verbose_name = _("Medical records")
