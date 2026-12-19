"""Single API router; each app contributes its viewsets through ``api/urls.py:register``."""

from importlib import import_module

from django.conf import settings
from rest_framework.routers import DefaultRouter

router = DefaultRouter()
for app in settings.LOCAL_APPS:
    try:
        module = import_module(f"{app}.api.urls")
    except ModuleNotFoundError as exc:
        if exc.name != f"{app}.api.urls":
            raise
        continue
    module.register(router)
