import pytest
from django.test import Client


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def roles(db):
    from apps.accounts.services import sync_roles

    sync_roles()


@pytest.fixture
def branch(db):
    from tests.factories import BranchFactory

    return BranchFactory(code="B1")


@pytest.fixture
def other_branch(db):
    from tests.factories import BranchFactory

    return BranchFactory(code="B2")


@pytest.fixture
def make_user(db, roles, branch):
    from apps.accounts.services import create_user

    counter = {"n": 0}

    def _make(*role_codes, branch_obj=None, **extra):
        counter["n"] += 1
        return create_user(
            f"user{counter['n']}_{'_'.join(role_codes) or 'none'}",
            "Passw0rd!x",
            roles=role_codes,
            branch=branch_obj or branch,
            **extra,
        )

    return _make


@pytest.fixture
def client_for(make_user):
    def _client(*role_codes, **extra):
        user = make_user(*role_codes, **extra)
        c = Client()
        c.force_login(user)
        c.user = user
        return c

    return _client


@pytest.fixture
def admin_client(client_for):
    return client_for("system_admin", all_branches=True)


@pytest.fixture(autouse=True)
def _reset_axes(request, django_db_blocker):
    # Lockouts are keyed by IP too, and every test client shares 127.0.0.1.
    yield
    from django.core.cache import cache

    cache.clear()
    if "db" in request.fixturenames or "django_db" in request.keywords:
        from axes.utils import reset

        with django_db_blocker.unblock():  # teardown can run after the db fixture has re-blocked access
            reset()
