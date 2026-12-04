from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("customers", views.CustomerViewSet, basename="customers")
router.register("bookings", views.BookingViewSet, basename="bookings")
router.register("pickups", views.PickupViewSet, basename="pickups")
router.register("assign-drivers", views.AssignDriverViewSet, basename="assign-drivers")

urlpatterns = [path("", include(router.urls))]
