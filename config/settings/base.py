"""Base settings shared by every environment.

DJANGO_ENV (development | production, default development) selects backend/.env.<env>.
In development an optional backend/.env overrides it; production ignores backend/.env.
Real environment variables override everything.
"""
from datetime import timedelta
from pathlib import Path
import os

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
_default_env = "production" if os.environ.get("DJANGO_SETTINGS_MODULE", "").endswith(".prod") else "development"
DJANGO_ENV = os.environ.get("DJANGO_ENV", _default_env).strip().lower() or _default_env
# load_dotenv never overrides a variable that is already set, so the first file loaded wins
if DJANGO_ENV != "production":
    # personal overrides for your own machine; never applied to production
    load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR / f".env.{DJANGO_ENV}")


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return str(env(name, default)).lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [v.strip() for v in str(env(name, default)).split(",") if v.strip()]


SECRET_KEY = env("DJANGO_SECRET_KEY", "change-me-in-.env")
DEBUG = env_bool("DJANGO_DEBUG", False)
def _host(value):
    """Accept "https://api.example.com/" as well as "api.example.com"."""
    return value.split("://", 1)[-1].split("/", 1)[0]


ALLOWED_HOSTS = [_host(h) for h in env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")]
# On Vercel, always accept the project's own domains (system environment variables).
ALLOWED_HOSTS += [_host(env(v)) for v in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL") if env(v)]

# django.contrib.auth / admin / sessions are intentionally NOT installed:
# authentication runs on the existing admn_user_master + refresh_tokens tables,
# so Django never creates auth_* or session tables in the existing database.
INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "drf_spectacular",
    "apps.common",
    "apps.accounts",
    "apps.administration",
    "apps.customers",
    "apps.operations",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.common.middleware.RequestLoggingMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

# ---------------------------------------------------------------- Database
# The connection is NOT configured here. Each environment builds its own from the
# DB_* variables of its own env file:
#   development (local)  -> config/settings/dev.py  reads backend/.env.development
#   production           -> config/settings/prod.py reads backend/.env.production
DB_KEYS = ("DB_NAME", "DB_USER", "DB_PASSWORD", "DB_HOST", "DB_PORT")


def build_database(defaults=None, required=False):
    """Return DATABASES from the DB_* variables.

    defaults: fallback values (development only). required=True: every DB_* variable
    must be set, so production can never silently fall back to a local database.
    """
    defaults = defaults or {}
    values = {key: env(key, defaults.get(key)) for key in DB_KEYS}
    missing = [key for key, value in values.items() if not value]
    if required and missing:
        raise RuntimeError(
            f"{DJANGO_ENV} database is not configured: set {', '.join(missing)} "
            f"in backend/.env.{DJANGO_ENV} (or as environment variables)."
        )
    return {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": values["DB_NAME"],
            "USER": values["DB_USER"],
            "PASSWORD": values["DB_PASSWORD"],
            "HOST": values["DB_HOST"],
            "PORT": values["DB_PORT"],
            "CONN_MAX_AGE": int(env("DB_CONN_MAX_AGE", "60")),
            "OPTIONS": {"options": "-c search_path=public"},
        }
    }

# Safety net: never let `migrate` touch the existing schema.
DATABASE_ROUTERS = ["apps.common.routers.ExistingSchemaRouter"]
MIGRATION_MODULES = {
    "common": None,
    "accounts": None,
    "administration": None,
    "customers": None,
    "operations": None,
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("TIME_ZONE", "Asia/Qatar")
# "Send on WhatsApp": country code put in front of customer numbers saved without one (974 = Qatar)
WHATSAPP_COUNTRY_CODE = env("WHATSAPP_COUNTRY_CODE", "974")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded files (tenant report logos in MEDIA_ROOT/logos); relative paths resolve against backend/
MEDIA_ROOT = Path(env("MEDIA_ROOT", "media"))
if not MEDIA_ROOT.is_absolute():
    MEDIA_ROOT = BASE_DIR / MEDIA_ROOT
REPORT_LOGO_MAX_BYTES = int(env("REPORT_LOGO_MAX_BYTES", str(1024 * 1024)))

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# ---------------------------------------------------------------- REST framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.common.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "apps.common.permissions.HasScreenRight",
    ],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_PAGINATION_CLASS": "apps.common.pagination.StandardPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_FILTER_BACKENDS": [
        "apps.common.filters.ColumnFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.common.exceptions.api_exception_handler",
    "DEFAULT_THROTTLE_RATES": {"login": env("LOGIN_THROTTLE", "10/min")},
    "DATETIME_FORMAT": "iso-8601",
    "COERCE_DECIMAL_TO_STRING": False,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Laundry Management API",
    "DESCRIPTION": "REST API over the existing laundry_management PostgreSQL database.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": r"/api/",
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True, "displayRequestDuration": True},
}

# ---------------------------------------------------------------- JWT / auth
JWT = {
    "SIGNING_KEY": env("JWT_SIGNING_KEY", SECRET_KEY),
    "ALGORITHM": "HS256",
    "ACCESS_TTL": timedelta(minutes=int(env("JWT_ACCESS_MINUTES", "30"))),
    "REFRESH_TTL": timedelta(days=int(env("JWT_REFRESH_DAYS", "7"))),
    "ISSUER": "laundry-api",
}
AUTH_MAX_FAILED_ATTEMPTS = int(env("AUTH_MAX_FAILED_ATTEMPTS", "5"))
AUTH_LOCKOUT_MINUTES = int(env("AUTH_LOCKOUT_MINUTES", "15"))

# ---------------------------------------------------------------- CORS
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")

# ---------------------------------------------------------------- Logging
LOG_DIR = Path(env("LOG_DIR", BASE_DIR / "logs"))
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_LEVEL = env("LOG_LEVEL", "INFO")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {"format": "%(asctime)s %(levelname)s [%(name)s] %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(LOG_DIR / "app.log"),
            "maxBytes": 5 * 1024 * 1024,
            "backupCount": 5,
            "formatter": "verbose",
            "encoding": "utf-8",
        },
        "error_file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(LOG_DIR / "error.log"),
            "maxBytes": 5 * 1024 * 1024,
            "backupCount": 5,
            "formatter": "verbose",
            "level": "ERROR",
            "encoding": "utf-8",
        },
    },
    "loggers": {
        "django": {"handlers": ["console", "file"], "level": "WARNING"},
        "apps": {"handlers": ["console", "file", "error_file"], "level": LOG_LEVEL, "propagate": False},
        "api.requests": {"handlers": ["console", "file"], "level": LOG_LEVEL, "propagate": False},
    },
}
