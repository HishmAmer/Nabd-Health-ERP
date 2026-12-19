#!/bin/sh
# Manual/cron backup outside Celery: ./scripts/backup.sh [output-dir]
set -e
OUT="${1:-./backups}"
mkdir -p "$OUT"
STAMP=$(date +%Y%m%d-%H%M%S)
if [ -f docker-compose.yml ] && docker compose ps db >/dev/null 2>&1; then
  docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" --no-owner "$POSTGRES_DB"' | gzip > "$OUT/nabd-$STAMP.sql.gz"
else
  python manage.py backup_db
fi
echo "Backup: $OUT/nabd-$STAMP.sql.gz"
