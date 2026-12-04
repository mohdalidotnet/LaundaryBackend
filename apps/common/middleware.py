import logging
import time
import uuid

logger = logging.getLogger("api.requests")


class RequestLoggingMiddleware:
    """Logs one line per API request: method, path, status, duration, user, request id."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request.request_id = request_id
        start = time.perf_counter()
        response = self.get_response(request)
        elapsed = (time.perf_counter() - start) * 1000
        user = getattr(request, "_api_user_id", None) or "-"
        level = logging.WARNING if response.status_code >= 400 else logging.INFO
        if request.path.startswith("/api/"):
            logger.log(level, "%s %s %s %.1fms user=%s rid=%s", request.method, request.get_full_path(),
                       response.status_code, elapsed, user, request_id)
        response["X-Request-ID"] = request_id
        return response
