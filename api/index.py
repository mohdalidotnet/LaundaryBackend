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

def _load_app():
    """Return Django's WSGI app, or, if startup fails, an app that says why
    (instead of Vercel's bare FUNCTION_INVOCATION_FAILED)."""
    try:
        from config.wsgi import application

        return application
    except Exception as exc:
        import traceback

        traceback.print_exc()  # full details in Vercel's Runtime Logs
        reason = f"{type(exc).__name__}: {str(exc)[:300]}"

        def failed(environ, start_response):
            body = (
                "Backend failed to start.\n"
                f"{reason}\n\n"
                "Check the Environment Variables of the Vercel project, then redeploy.\n"
            ).encode()
            start_response("500 Internal Server Error",
                           [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body)))])
            return [body]

        return failed


# Vercel looks for this top-level name.
app = _load_app()
