import pytest
from django.contrib.auth.models import Group
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.models import LoginLog
from apps.accounts.roles import ROLE_GRANTS

pytestmark = pytest.mark.django_db


def test_all_roles_created(roles):
    assert set(Group.objects.values_list("name", flat=True)) >= set(ROLE_GRANTS)


def test_role_permissions_are_scoped(make_user):
    doctor = make_user("doctor")
    hr = make_user("hr")
    assert doctor.has_perm("core.view_clinic")
    assert not doctor.has_perm("accounts.add_user")
    assert not hr.has_perm("core.change_clinicsettings")


def test_custom_approve_and_print_permissions_exist(make_user):
    manager = make_user("complex_manager")
    assert manager.has_perm("core.approve_clinic")
    assert manager.has_perm("core.print_clinic")


def test_non_admin_cannot_manage_users(client_for):
    assert client_for("doctor").get(reverse("accounts:user_list")).status_code == 403


def test_admin_creates_user_with_roles(admin_client, branch):
    r = admin_client.post(
        reverse("accounts:user_create"),
        {
            "username": "nurse1",
            "full_name_ar": "سارة",
            "branch": branch.pk,
            "roles": [Group.objects.get(name="nurse").pk],
            "password": "Str0ng!Passw0rd",
            "is_active": "on",
        },
    )
    assert r.status_code == 302
    from apps.accounts.models import User

    u = User.objects.get(username="nurse1")
    assert u.check_password("Str0ng!Passw0rd") and u.has_role("nurse")


@override_settings(MFA_REQUIRED_ROLES=["accountant"])
def test_mfa_required_for_financial_roles(client_for):
    r = client_for("accountant").get(reverse("core:settings"))
    assert r.status_code == 302 and "/2fa/totp/activate" in r["Location"]


def test_mfa_not_required_for_clinical_roles(client_for):
    r = client_for("doctor").get(reverse("accounts:profile"))
    assert r.status_code == 200


def test_lockout_after_five_failed_attempts(make_user):
    user = make_user("reception")
    c = Client()
    for _ in range(5):
        c.post(reverse("account_login"), {"login": user.username, "password": "wrong"})
    r = c.post(reverse("account_login"), {"login": user.username, "password": "Passw0rd!x"})
    assert not r.wsgi_request.user.is_authenticated
    assert LoginLog.objects.filter(event="failed", username=user.username).count() >= 5


def test_successful_login_is_logged(make_user):
    user = make_user("reception")
    c = Client()
    c.post(reverse("account_login"), {"login": user.username, "password": "Passw0rd!x"})
    assert LoginLog.objects.filter(user=user, event="login").exists()


@override_settings(SESSION_IDLE_TIMEOUT=-1)
def test_idle_session_is_signed_out(client_for):
    c = client_for("doctor")
    c.get(reverse("accounts:profile"))
    r = c.get(reverse("accounts:profile"))
    assert r.status_code == 302
