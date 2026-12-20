FROM node:22-alpine AS assets
WORKDIR /build
COPY package.json package-lock.json tailwind.config.js ./
RUN npm ci --no-audit --no-fund
COPY scripts ./scripts
COPY static ./static
COPY templates ./templates
COPY apps ./apps
RUN node scripts/vendor.mjs && npx tailwindcss -c tailwind.config.js -i static/src/app.css -o static/dist/app.css --minify

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DJANGO_SETTINGS_MODULE=config.settings.prod
RUN apt-get update && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libffi8 gettext postgresql-client \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
COPY --from=assets /build/static/dist ./static/dist
COPY --from=assets /build/static/vendor ./static/vendor
COPY --from=assets /build/apps/core/icons.json ./apps/core/icons.json
RUN useradd -m -u 1000 nabd && mkdir -p /app/media /app/staticfiles /app/backups && chown -R nabd /app
USER nabd
RUN SECRET_KEY=build ALLOWED_HOSTS=* python manage.py compilemessages -v0 && \
    SECRET_KEY=build ALLOWED_HOSTS=* python manage.py collectstatic --noinput -v0
EXPOSE 8000
ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["daphne", "-b", "0.0.0.0", "-p", "8000", "config.asgi:application"]
