from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy as _

from .roles import ROLE_LABELS


class User(AbstractUser):
    full_name_ar = models.CharField(_("full name (Arabic)"), max_length=150, blank=True)
    phone = models.CharField(_("mobile"), max_length=20, blank=True)
    branch = models.ForeignKey(
        "core.Branch", verbose_name=_("branch"), null=True, blank=True, on_delete=models.PROTECT, related_name="users"
    )
    all_branches = models.BooleanField(_("access all branches"), default=False)
    avatar = models.ImageField(_("photo"), upload_to="avatars/", blank=True)

    class Meta:
        verbose_name = _("user")
        verbose_name_plural = _("users")
        ordering = ["username"]

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        from django.utils.translation import get_language

        if get_language() == "ar" and self.full_name_ar:
            return self.full_name_ar
        return self.get_full_name() or self.full_name_ar or self.username

    @property
    def initials(self):
        name = self.display_name.split()
        return "".join(p[0] for p in name[:2]).upper() if name else "?"

    @property
    def role_codes(self):
        return [g.name for g in self.groups.all()]

    @property
    def role_labels(self):
        return [str(ROLE_LABELS.get(c, c)) for c in self.role_codes]

    def has_role(self, *codes):
        return self.groups.filter(name__in=codes).exists()


class LoginLog(models.Model):
    EVENTS = [("login", _("Signed in")), ("logout", _("Signed out")), ("failed", _("Failed sign-in"))]
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="login_logs")
    username = models.CharField(_("username"), max_length=150)
    event = models.CharField(_("event"), max_length=10, choices=EVENTS)
    ip_address = models.GenericIPAddressField(_("IP address"), null=True, blank=True)
    user_agent = models.CharField(_("device"), max_length=255, blank=True)
    created_at = models.DateTimeField(_("time"), auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("sign-in log")
        verbose_name_plural = _("sign-in logs")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.username} {self.event}"
