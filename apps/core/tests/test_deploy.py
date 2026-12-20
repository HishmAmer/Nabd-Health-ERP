import pytest
from django.test import Client, override_settings

pytestmark = pytest.mark.django_db


@pytest.fixture
def upload(settings):
    path = settings.MEDIA_ROOT / "patients" / "2026" / "01"
    path.mkdir(parents=True)
    (path / "scan.pdf").write_bytes(b"%PDF-1.4 test")
    return "/media/patients/2026/01/scan.pdf"


def test_media_needs_login(upload):
    response = Client().get(upload)
    assert response.status_code == 302
    assert "/accounts/login/" in response["Location"]


def test_media_follows_the_screen_permission(upload, client_for):
    assert client_for("storekeeper").get(upload).status_code == 403
    response = client_for("reception").get(upload)
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"%PDF-1.4 test"
    assert response["Content-Security-Policy"] == "sandbox"


def test_media_rejects_unknown_folders_and_traversal(client_for, settings):
    (settings.MEDIA_ROOT / "secret.txt").write_text("x")
    c = client_for("system_admin")
    assert c.get("/media/secret.txt").status_code == 404
    assert c.get("/media/patients/../secret.txt").status_code == 404
    assert c.get("/media/patients/missing.pdf").status_code == 404


@override_settings(MEDIA_ACCEL_REDIRECT="/protected-media/")
def test_media_hands_off_to_nginx(upload, client_for):
    response = client_for("reception").get(upload)
    assert response["X-Accel-Redirect"] == "/protected-media/patients/2026/01/scan.pdf"
    assert response.content == b""


@override_settings(ALLOWED_HOSTS=["example.com"], SECURE_SSL_REDIRECT=True)
def test_health_check_skips_host_and_https_checks():
    response = Client().get("/healthz", HTTP_HOST="10.1.2.3")
    assert response.status_code == 200
    assert response.content == b"ok"


def test_pdf_assets_are_read_from_disk_only():
    from django.templatetags.static import static

    from apps.core.exports import ASSET_BASE, _local_fetcher

    fetch = _local_fetcher()
    font = static("vendor/fonts/ibm-plex-sans-latin-400-normal.woff2")
    assert len(fetch(ASSET_BASE.rstrip("/") + font).read()) > 1000
    for url in ("http://169.254.169.254/latest", ASSET_BASE + "admin/", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            fetch(url)
