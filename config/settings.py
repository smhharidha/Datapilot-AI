import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import dotenv_values, load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = (BASE_DIR / ".env").resolve()
_dotenv_settings = dotenv_values(ENV_FILE)
_environment = (
    os.getenv("DATAPILOT_ENV")
    or _dotenv_settings.get("DATAPILOT_ENV")
    or "development"
).strip().lower()
_production_environment = (
    _environment in {"production", "prod"}
    or os.getenv("DJANGO_DEBUG", "").strip().lower()
    in {"false", "0", "no"}
    or str(_dotenv_settings.get("DJANGO_DEBUG", "")).strip().lower()
    in {"false", "0", "no"}
)
load_dotenv(dotenv_path=ENV_FILE, override=not _production_environment)


def _resolve_debug_setting(value, production_environment):
    enabled = str(value or "").strip().lower() in {"true", "1", "yes"}
    if production_environment and enabled:
        raise ImproperlyConfigured(
            "DJANGO_DEBUG must be false in a production environment."
        )
    return enabled if value is not None else not production_environment


def _validate_production_security(secret_key, allowed_hosts):
    if (
        not secret_key
        or len(secret_key) < 50
        or secret_key.startswith("django-insecure-")
    ):
        raise ImproperlyConfigured(
            "Set a unique, high-entropy DJANGO_SECRET_KEY before production."
        )
    if not allowed_hosts or "*" in allowed_hosts:
        raise ImproperlyConfigured(
            "Set explicit DJANGO_ALLOWED_HOSTS values before production."
        )


_debug_value = os.getenv("DJANGO_DEBUG", _dotenv_settings.get("DJANGO_DEBUG"))
_secret_key_value = os.getenv(
    "DJANGO_SECRET_KEY",
    _dotenv_settings.get("DJANGO_SECRET_KEY", ""),
)
_allowed_hosts_value = os.getenv(
    "DJANGO_ALLOWED_HOSTS",
    _dotenv_settings.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost"),
)
if _production_environment:
    _validate_production_security(
        _secret_key_value,
        [host.strip() for host in _allowed_hosts_value.split(",") if host.strip()],
    )

SECRET_KEY = _secret_key_value or (
    "django-insecure-local-development-key-change-before-deployment"
)
DEBUG = _resolve_debug_setting(_debug_value, _production_environment)
ALLOWED_HOSTS = [
    host.strip() for host in _allowed_hosts_value.split(",") if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "dashboard.apps.DashboardConfig",
    "accounts.apps.AccountsConfig",
    "datasets.apps.DatasetsConfig",
    "analytics.apps.AnalyticsConfig",
    "reports.apps.ReportsConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "accounts.context_processors.profile_photo",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "UserAttributeSimilarityValidator"
        ),
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
DATASET_UPLOAD_DIR = MEDIA_ROOT / "datasets"
DATASET_MAX_UPLOAD_SIZE = int(
    os.getenv("DATASET_MAX_UPLOAD_SIZE", str(25 * 1024 * 1024))
)
DATASET_MAX_UNCOMPRESSED_SIZE = int(
    os.getenv("DATASET_MAX_UNCOMPRESSED_SIZE", str(100 * 1024 * 1024))
)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
FASTAPI_BASE_URL = os.getenv("FASTAPI_BASE_URL", "http://127.0.0.1:8001").rstrip("/")
FASTAPI_INTERNAL_TOKEN = os.getenv("FASTAPI_INTERNAL_TOKEN") or SECRET_KEY
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "").strip() or "openai/gpt-oss-20b"
LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/dashboard/"
LOGOUT_REDIRECT_URL = "/"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

if DEBUG:
    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "handlers": {
            "visualization_console": {
                "class": "logging.StreamHandler",
            },
        },
        "loggers": {
            "dashboard.visualization_views": {
                "handlers": ["visualization_console"],
                "level": "INFO",
                "propagate": False,
            },
            "dashboard.analytics_service": {
                "handlers": ["visualization_console"],
                "level": "INFO",
                "propagate": False,
            },
            "services.analytics_api.main": {
                "handlers": ["visualization_console"],
                "level": "INFO",
                "propagate": False,
            },
        },
    }
elif _production_environment:
    SECURE_SSL_REDIRECT = (
        os.getenv("DJANGO_SECURE_SSL_REDIRECT", "true").strip().lower()
        in {"true", "1", "yes"}
    )
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31_536_000
    SECURE_CONTENT_TYPE_NOSNIFF = True
