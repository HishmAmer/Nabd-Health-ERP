from decimal import Decimal
from pathlib import Path

import environ
from celery.schedules import crontab
from django.utils.translation import gettext_lazy as _

BASE_DIR = Path(__file__).resolve().parent.parent.parent
env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY", default="insecure-dev-key-change-me")
DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
SITE_URL = env("SITE_URL", default="http://localhost:8000")

DJANGO_APPS = [
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django.contrib.postgres",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework.authtoken",
    "django_filters",
    "drf_spectacular",
    "channels",
    "allauth",
    "allauth.account",
    "allauth.mfa",
    "axes",
    "auditlog",
    "django_htmx",
]
LOCAL_APPS = [
    "apps.core",
    "apps.accounts",
    "apps.patients",
    "apps.hr",
    "apps.appointments",
    "apps.inventory",
    "apps.pharmacy",
    "apps.emr",
    "apps.laboratory",
    "apps.radiology",
    "apps.billing",
    "apps.finance",
    "apps.assets",
    "apps.portal",
    "apps.notifications",
    "apps.reports",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "apps.core.middleware.HealthCheckMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.core.middleware.ContentSecurityPolicyMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "auditlog.middleware.AuditlogMiddleware",
    "apps.core.middleware.CurrentRequestMiddleware",
    "apps.accounts.middleware.IdleTimeoutMiddleware",
    "apps.accounts.middleware.EnforceMFAMiddleware",
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.nabd",
            ],
            "builtins": ["apps.core.templatetags.nabd"],
        },
    }
]

DATABASES = {"default": env.db("DATABASE_URL", default="postgres://nabd:nabd@localhost:5432/nabd")}
DATABASES["default"]["ATOMIC_REQUESTS"] = True
DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", default=60)
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

REDIS_URL = env("REDIS_URL", default="redis://localhost:6379/0")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "KEY_PREFIX": "nabd",
        "TIMEOUT": 300,
    }
}
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [REDIS_URL]},
    }
}

AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "account_login"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "account_login"

# allauth: username login only, no public signup
ACCOUNT_LOGIN_METHODS = {"username"}
ACCOUNT_SIGNUP_FIELDS = ["username*", "password1*", "password2*"]
ACCOUNT_ADAPTER = "apps.accounts.adapters.AccountAdapter"
ACCOUNT_LOGOUT_ON_GET = False
ACCOUNT_SESSION_REMEMBER = False
ACCOUNT_EMAIL_VERIFICATION = "none"
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]
MFA_TOTP_ISSUER = "Nabd Health ERP"
# Roles whose members must have TOTP enabled before they can use the system.
MFA_REQUIRED_ROLES = env.list(
    "MFA_REQUIRED_ROLES", default=["system_admin", "complex_manager", "accountant", "cashier", "hr"]
)

AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = env.float("AXES_COOLOFF_HOURS", default=0.5)
AXES_LOCKOUT_PARAMETERS = ["username", "ip_address"]
AXES_USERNAME_FORM_FIELD = "login"
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = "account/lockout.html"

SESSION_COOKIE_AGE = 60 * 60 * 12
SESSION_IDLE_TIMEOUT = env.int("SESSION_IDLE_TIMEOUT", default=30 * 60)
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False

LANGUAGE_CODE = "ar"
LANGUAGES = [("ar", _("Arabic")), ("en", _("English"))]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = env("TIME_ZONE", default="Asia/Riyadh")
USE_I18N = True
USE_TZ = True
FORMAT_MODULE_PATH = ["config.formats"]

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "/media/"
MEDIA_ROOT = env.path("MEDIA_ROOT", default=BASE_DIR / "media")
# Set behind nginx (e.g. /protected-media/) so it streams files once Django has checked access.
MEDIA_ACCEL_REDIRECT = env("MEDIA_ACCEL_REDIRECT", default="")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
        "rest_framework.authentication.TokenAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["apps.core.api.permissions.ModelPermissions"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.AnonRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {"user": "600/min", "anon": "30/min", "otp": "5/hour"},
}
SPECTACULAR_SETTINGS = {
    "TITLE": "Nabd Health ERP API",
    "DESCRIPTION": "REST API for Nabd Health ERP",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

CELERY_BROKER_URL = env("CELERY_BROKER_URL", default=REDIS_URL)
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default=REDIS_URL)
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ACKS_LATE = True
# Runs tasks inside the web request when there is no worker (small demos); scheduled jobs then do not run.
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_BEAT_SCHEDULE = {
    "appointment-reminders": {
        "task": "apps.appointments.tasks.send_appointment_reminders",
        "schedule": crontab(minute="*/10"),
    },
    "expiry-alerts": {"task": "apps.pharmacy.tasks.expiry_and_reorder_alerts", "schedule": crontab(hour=6, minute=0)},
    "license-alerts": {"task": "apps.hr.tasks.license_expiry_alerts", "schedule": crontab(hour=6, minute=15)},
    "attendance-close": {"task": "apps.hr.tasks.close_attendance_day", "schedule": crontab(hour=0, minute=40)},
    "maintenance-due": {"task": "apps.assets.tasks.preventive_maintenance_due", "schedule": crontab(hour=6, minute=30)},
    "depreciation-monthly": {
        "task": "apps.assets.tasks.monthly_depreciation",
        "schedule": crontab(day_of_month=1, hour=2, minute=10),
    },
    "retry-notifications": {"task": "apps.notifications.tasks.retry_failed", "schedule": crontab(minute="*/15")},
    "daily-backup": {"task": "apps.core.tasks.backup_database", "schedule": crontab(hour=2, minute=0)},
}

EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=25)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=False)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="Nabd <no-reply@nabd.local>")

# Pluggable notification channels: swap a dotted path to change provider.
NOTIFICATION_BACKENDS = {
    "sms": env("SMS_BACKEND", default="apps.notifications.backends.ConsoleSMSBackend"),
    "whatsapp": env("WHATSAPP_BACKEND", default="apps.notifications.backends.WhatsAppCloudBackend"),
    "email": "apps.notifications.backends.EmailBackend",
    "in_app": "apps.notifications.backends.InAppBackend",
}
SMS_HTTP_URL = env("SMS_HTTP_URL", default="")
SMS_HTTP_TOKEN = env("SMS_HTTP_TOKEN", default="")
SMS_SENDER = env("SMS_SENDER", default="NABD")
WHATSAPP_TOKEN = env("WHATSAPP_TOKEN", default="")
WHATSAPP_PHONE_NUMBER_ID = env("WHATSAPP_PHONE_NUMBER_ID", default="")
WHATSAPP_API_VERSION = env("WHATSAPP_API_VERSION", default="v21.0")

# Optional PACS viewer link for imaging orders, e.g. https://pacs.example/viewer?StudyInstanceUIDs={study_uid}
PACS_VIEWER_URL = env("PACS_VIEWER_URL", default="")
MAX_UPLOAD_MB = env.int("MAX_UPLOAD_MB", default=15)

# Billing policy defaults; see "Open decisions" in the README.
BILLING_DISCOUNT_LIMIT_PERCENT = env.int("BILLING_DISCOUNT_LIMIT_PERCENT", default=10)
BILLING_FOLLOW_UP_DAYS = env.int("BILLING_FOLLOW_UP_DAYS", default=14)
# Saudi citizens do not pay VAT on private healthcare services (the state bears it); medicines follow the item flag.
BILLING_VAT_EXEMPT_NATIONALITIES = env.list(
    "BILLING_VAT_EXEMPT_NATIONALITIES", default=["sa", "saudi", "سعودي", "سعودية", "السعودية"]
)
BILLING_VAT_EXEMPT_CATEGORIES = env.list(
    "BILLING_VAT_EXEMPT_CATEGORIES", default=["consultation", "procedure", "lab", "radiology", "other"]
)

# Payroll policy defaults (Saudi GOSI and labour law); see "Open decisions" in the README.
HR_LOCAL_NATIONALITIES = env.list("HR_LOCAL_NATIONALITIES", default=["sa", "saudi", "سعودي", "سعودية", "السعودية"])
HR_GOSI_LOCAL_EMPLOYEE_PERCENT = Decimal(env.str("HR_GOSI_LOCAL_EMPLOYEE_PERCENT", default="9.75"))
HR_GOSI_LOCAL_EMPLOYER_PERCENT = Decimal(env.str("HR_GOSI_LOCAL_EMPLOYER_PERCENT", default="11.75"))
HR_GOSI_FOREIGN_EMPLOYER_PERCENT = Decimal(env.str("HR_GOSI_FOREIGN_EMPLOYER_PERCENT", default="2"))
HR_GOSI_SALARY_CAP = Decimal(env.str("HR_GOSI_SALARY_CAP", default="45000"))
HR_OVERTIME_RATE = Decimal(env.str("HR_OVERTIME_RATE", default="1.5"))
HR_WORK_HOURS_PER_DAY = env.int("HR_WORK_HOURS_PER_DAY", default=8)
HR_LICENSE_ALERT_DAYS = env.int("HR_LICENSE_ALERT_DAYS", default=60)
HR_DEFAULT_COMMISSION_PERCENT = Decimal(env.str("HR_DEFAULT_COMMISSION_PERCENT", default="0"))

BACKUP_DIR = env.path("BACKUP_DIR", default=BASE_DIR / "backups")
BACKUP_KEEP_DAYS = env.int("BACKUP_KEEP_DAYS", default=14)

PORTAL_OTP_TTL_SECONDS = 300
PORTAL_OTP_MAX_PER_HOUR = 5
PORTAL_SESSION_IDLE_MINUTES = env.int("PORTAL_SESSION_IDLE_MINUTES", default=20)
PORTAL_CANCEL_HOURS = env.int("PORTAL_CANCEL_HOURS", default=4)
PORTAL_BOOKING_DAYS_AHEAD = env.int("PORTAL_BOOKING_DAYS_AHEAD", default=30)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
    "loggers": {
        "fontTools": {"level": "WARNING"},
        "weasyprint": {"level": "ERROR"},
        "axes": {"level": "WARNING"},
    },
}
