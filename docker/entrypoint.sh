#!/bin/sh
set -e
case "$1" in
  web)
    # One command for hosts that give only a start command and a $PORT (Render, Railway, Fly).
    python manage.py migrate --noinput
    python manage.py setup_roles
    if [ ! -w "${MEDIA_ROOT:-/app/media}" ]; then
      echo "WARNING: ${MEDIA_ROOT:-/app/media} is not writable; uploads will fail." >&2
    fi
    exec daphne -b 0.0.0.0 -p "${PORT:-8000}" config.asgi:application
    ;;
  daphne)
    python manage.py migrate --noinput
    ;;
esac
exec "$@"
