# Deployment

Nabd ships one Docker image (`docker/Dockerfile`) used three ways: the web process (Daphne, HTTP and WebSockets),
the Celery worker, and Celery beat. Static files are served by WhiteNoise from inside the image. Uploads are
always served through Django (`/media/…`), which checks the user's permission first.

## Render

`render.yaml` at the repository root is a Render Blueprint. It creates:

| Resource | Name | Plan in the file | Purpose |
|---|---|---|---|
| Web service (Docker) | `nabd-web` | `starter` + 1 GB disk on `/app/media` | Site, API, waiting screen |
| Background worker (Docker) | `nabd-worker` | `starter` | Notifications, reminders, scheduled jobs (beat runs inside it) |
| Key Value | `nabd-redis` | `free` | Celery broker, cache, Channels |
| Postgres 16 | `nabd-db` | `basic-256mb` | Database |

All in the `frankfurt` region. Change `region` and `plan` in the file before the first deploy if you want others.

### Steps

1. Push the repository to GitHub (already done for this repo).
2. On Render: **New → Blueprint**, connect GitHub, pick the repository, branch `main`. Render reads `render.yaml`
   and lists the four resources. Click **Apply**.
3. Wait for the first deploy. The web start command (`docker/entrypoint.sh web`) runs migrations and
   `setup_roles` every time, then starts Daphne on Render's `$PORT`. `/healthz` is the health check.
4. Load data, from the web service's **Shell** tab:
   - Demo data (empty database only). Six months takes a long while on a small instance and a shell session
     can drop, so run it in the background and follow the log:
     `nohup python manage.py seed_demo > /tmp/seed.log 2>&1 &` then `tail -f /tmp/seed.log`.
     `--days 60` gives a lighter data set.
     Every demo user's password is `Nabd@Demo2026`; change them or do not use the demo on a public URL.
   - Or a real first admin: `python manage.py createsuperuser`
5. Open `https://nabd-web.onrender.com` (the exact address is on the service page).

### What is set automatically

- `SECRET_KEY` is generated once and shared with the worker.
- `DATABASE_URL` and `REDIS_URL` come from the database and Key Value instance.
- `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` and `SITE_URL` follow `RENDER_EXTERNAL_HOSTNAME`, which Render sets.
  For a custom domain, add it to `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` (`https://erp.example.com`) and set `SITE_URL`.
- `CLIENT_IP_HEADER=HTTP_X_FORWARDED_FOR`, so lockouts and rate limits see the visitor, not Render's proxy.

Add the rest from `.env.example` in the dashboard as needed: SMTP (`EMAIL_*`), SMS (`SMS_*`), WhatsApp, billing
and payroll rates. Two-factor sign-in is required for the roles in `MFA_REQUIRED_ROLES`; keep it in production.

### Free demo variant

Render's free tier has no workers and no disks, and a free database is deleted after a limited period. For a
short demo only, edit `render.yaml`:

- `nabd-web`: `plan: free`, remove the `disk` block (uploads are then lost on each deploy or restart).
- Remove the `nabd-worker` service, and add `CELERY_TASK_ALWAYS_EAGER=true` to `nabd-web` so messages are sent
  inside the request. Scheduled jobs (reminders, nightly backups, expiry alerts) will not run.
- `nabd-db`: `plan: free`.

A free web service sleeps when idle; the first request after that takes a while.

### Backups

`python manage.py backup_db` writes to `BACKUP_DIR`. On Render, prefer the managed database backups of a paid
Postgres plan; the container filesystem outside the disk is not persistent.

## Docker Compose (own server)

```bash
cp .env.example .env   # then fill in real values
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

nginx (`docker/nginx.conf`) terminates the connection on port 80. Put TLS in front of it (a load balancer, or
certbot on the host). With nginx keep `MEDIA_ACCEL_REDIRECT=/protected-media/`: Django checks access and
nginx streams the file.
