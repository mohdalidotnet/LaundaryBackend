"""Development (LOCAL) settings: DJANGO_ENV=development, values from backend/.env.development."""
from .base import *  # noqa: F401,F403
from .base import build_database, env_bool

DEBUG = env_bool("DJANGO_DEBUG", True)
CORS_ALLOW_ALL_ORIGINS = env_bool("CORS_ALLOW_ALL_ORIGINS", False)

# LOCAL (dev) database: the PostgreSQL on your own machine.
# Set it in backend/.env.development (DB_NAME, DB_USER, DB_PASSWORD, DB_HOST, DB_PORT).
# Missing values fall back to the defaults below.
DATABASES = build_database(
    defaults={
        "DB_NAME": "laundry_management",
        "DB_USER": "postgres",
        "DB_HOST": "localhost",
        "DB_PORT": "5432",
    }
)
