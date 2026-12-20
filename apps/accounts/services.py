from django.apps import apps
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from .roles import ACTION_CODES, ROLE_GRANTS

EXTRA_ACTIONS = ("approve", "print")


def local_models():
    for config in apps.get_app_configs():
        if config.name.startswith("apps."):
            yield from config.get_models()


def ensure_extra_permissions():
    """Every domain model gets approve/print permissions on top of Django's CRUD ones."""
    for model in local_models():
        ct = ContentType.objects.get_for_model(model, for_concrete_model=False)
        for action in EXTRA_ACTIONS:
            Permission.objects.get_or_create(
                content_type=ct,
                codename=f"{action}_{model._meta.model_name}",
                defaults={"name": f"Can {action} {model._meta.verbose_name_raw}"[:255]},
            )


def _expand(grant):
    """``app.model:codes`` grants standard actions; a bare ``app.codename`` grants that one custom permission."""
    if ":" not in grant:
        app_label, codename = grant.split(".")
        return list(Permission.objects.filter(content_type__app_label=app_label, codename=codename))
    target, actions = grant.split(":")
    app_label, model_name = target.split(".")
    perms = Permission.objects.select_related("content_type")
    if app_label != "*":
        perms = perms.filter(content_type__app_label=app_label)
    else:
        perms = perms.filter(content_type__app_label__in=[m._meta.app_label for m in local_models()] + ["auditlog"])
    if model_name != "*":
        perms = perms.filter(content_type__model=model_name)
    # Exact codenames, so custom permissions such as view_financial_reports are only granted by name.
    actions = {ACTION_CODES[a] for a in actions}
    return [
        p
        for p in perms
        if p.codename.rsplit("_", 1)[0] in actions
        and p.codename == f"{p.codename.rsplit('_', 1)[0]}_{p.content_type.model}"
    ]


@transaction.atomic
def sync_roles():
    ensure_extra_permissions()
    for role, grants in ROLE_GRANTS.items():
        group, _ = Group.objects.get_or_create(name=role)
        perms = set()
        for grant in grants:
            perms.update(_expand(grant))
        group.permissions.set(perms)


def create_user(username, password, roles=(), branch=None, **extra):
    from .models import User

    user = User.objects.create_user(username=username, password=password, branch=branch, **extra)
    if roles:
        user.groups.set(Group.objects.filter(name__in=roles))
    return user
