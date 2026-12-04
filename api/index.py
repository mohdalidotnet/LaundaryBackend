"""Vercel entry point: Vercel's Python runtime serves the WSGI callable named `app`.

Every request is routed here by vercel.json. Settings come from the Vercel
project's Environment Variables (backend/.env.production is not deployed).
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Production unless the Vercel project sets DJANGO_ENV itself.
os.environ.setdefault("DJANGO_ENV", "production")
# Vercel's file system is read-only except /tmp, and /tmp is wiped between runs:
# logs also go to Vercel's runtime logs, and uploaded logos are NOT kept.
os.environ.setdefault("LOG_DIR", "/tmp/logs")
os.environ.setdefault("MEDIA_ROOT", "/tmp/media")
# Serverless functions should not hold database connections open.
os.environ.setdefault("DB_CONN_MAX_AGE", "0")

from config.wsgi import application  # noqa: E402

app = application
