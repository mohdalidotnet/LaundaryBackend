"""Production settings: DJANGO_ENV=production, values from backend/.env.production."""
from .base import *  # noqa: F401,F403
from .base import SECRET_KEY, build_database

DEBUG = False
if SECRET_KEY.startswith("change-me"):
    raise RuntimeError("Set DJANGO_SECRET_KEY for production.")

# PRODUCTION database: the live server's database.
# Set it in backend/.env.production (DB_NAME, DB_USER, DB_PASSWORD, DB_HOST, DB_PORT).
# There are no defaults: a missing value stops the app instead of using a local database.
DATABASES = build_database(required=True)

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = ["rest_framework.renderers.JSONRenderer"]  # noqa: F405
