"""Choose the environment here: change the one line below and restart the backend.

    "development"  -> LOCAL (dev) database, values from backend/.env.development
    "production"   -> PRODUCTION database,  values from backend/.env.production

manage.py, wsgi.py and asgi.py all read this value. A DJANGO_ENV that is set
explicitly when starting (run-backend.cmd production, a VS Code launch entry
or a terminal variable) overrides it for that run only.
"""
import os

DJANGO_ENV = "development"  # <-- "development" or "production"


_SETTINGS = {
    "development": "config.settings.dev",
    "production": "config.settings.prod",
}


def apply():
    """Set DJANGO_ENV and DJANGO_SETTINGS_MODULE before Django starts; return the env in use."""
    env = (os.environ.get("DJANGO_ENV") or DJANGO_ENV).strip().lower()
    if env not in _SETTINGS:
        raise RuntimeError(
            f"DJANGO_ENV must be 'development' or 'production', not {env!r} "
            "(see backend/config/environment.py)."
        )
    os.environ["DJANGO_ENV"] = env
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", _SETTINGS[env])
    return env
