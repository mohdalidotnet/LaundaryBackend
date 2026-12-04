from django.http import JsonResponse
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView


def health(_request):
    return JsonResponse({"status": "ok"})


api_patterns = [
    path("", include("apps.accounts.urls")),
    path("", include("apps.administration.urls")),
    path("", include("apps.customers.urls")),
    path("", include("apps.operations.urls")),
]

urlpatterns = [
    path("api/health/", health, name="health"),
    path("api/", include(api_patterns)),
    path("api/schema/", SpectacularAPIView.as_view(permission_classes=[], authentication_classes=[]), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema", permission_classes=[],
                                                     authentication_classes=[]), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema", permission_classes=[],
                                                    authentication_classes=[]), name="redoc"),
]
