import gzip
import logging
import shutil
import subprocess
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

log = logging.getLogger(__name__)


@shared_task
def backup_database():
    """Nightly pg_dump into BACKUP_DIR, keeping BACKUP_KEEP_DAYS days of files."""
    db = settings.DATABASES["default"]
    target_dir = settings.BACKUP_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = timezone.localtime().strftime("%Y%m%d-%H%M%S")
    if "postgresql" not in db["ENGINE"]:
        src = db["NAME"]
        dst = target_dir / f"nabd-{stamp}.sqlite3"
        shutil.copy(src, dst)
        return str(dst)
    dst = target_dir / f"nabd-{stamp}.sql.gz"
    env = {"PGPASSWORD": str(db.get("PASSWORD", ""))}
    cmd = [
        "pg_dump",
        "-h",
        str(db.get("HOST") or "localhost"),
        "-p",
        str(db.get("PORT") or 5432),
        "-U",
        str(db.get("USER")),
        "--no-owner",
        str(db["NAME"]),
    ]
    with gzip.open(dst, "wb") as out:
        proc = subprocess.run(cmd, capture_output=True, env=env, check=False)
        if proc.returncode != 0:
            log.error("Backup failed: %s", proc.stderr.decode()[:500])
            dst.unlink(missing_ok=True)
            raise RuntimeError("pg_dump failed")
        out.write(proc.stdout)
    cutoff = timezone.now() - timedelta(days=settings.BACKUP_KEEP_DAYS)
    for old in target_dir.glob("nabd-*"):
        if timezone.datetime.fromtimestamp(old.stat().st_mtime, tz=timezone.get_current_timezone()) < cutoff:
            old.unlink()
    return str(dst)
