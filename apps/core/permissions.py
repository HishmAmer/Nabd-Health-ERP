from django.contrib.auth.mixins import AccessMixin
from django.core.exceptions import PermissionDenied


def perm_name(model, action):
    """``action`` is one of view/add/change/delete/approve/print."""
    opts = model._meta
    return f"{opts.app_label}.{action}_{opts.model_name}"


def has_model_perm(user, model, action):
    return user.has_perm(perm_name(model, action))


def require_perm(user, perm):
    if not user.has_perm(perm):
        raise PermissionDenied


class PermRequiredMixin(AccessMixin):
    """Like PermissionRequiredMixin but returns 403 (not login redirect) for signed-in users."""

    permission_required = None

    def get_permission_required(self):
        perms = self.permission_required
        if perms is None:
            return ()
        return (perms,) if isinstance(perms, str) else perms

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not request.user.has_perms(self.get_permission_required()):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)
