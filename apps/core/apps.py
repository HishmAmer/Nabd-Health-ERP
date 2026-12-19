from django.apps import AppConfig
from django.db.models.signals import post_migrate
from django.utils.translation import gettext_lazy as _

AUDIT_EXCLUDE = {"loginlog", "numbersequence", "message", "inappnotification", "otpcode", "importjob", "reportaccess"}


def _after_migrate(sender, **kwargs):
    # Runs once, after the last local app, when every permission row exists.
    if sender.name == "apps.reports":
        from apps.accounts.services import sync_roles

        sync_roles()


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"
    verbose_name = _("Core")

    def ready(self):
        from auditlog.registry import auditlog
        from django.apps import apps

        for config in apps.get_app_configs():
            if not config.name.startswith("apps."):
                continue
            for model in config.get_models():
                if model._meta.model_name in AUDIT_EXCLUDE or not model._meta.managed:
                    continue
                if not auditlog.contains(model):
                    auditlog.register(model, exclude_fields=["updated_at", "updated_by", "password", "last_login"])
        post_migrate.connect(_after_migrate, dispatch_uid="nabd_sync_roles")
