from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("tenants", views.TenantViewSet, basename="tenants")
router.register("institutions", views.InstitutionViewSet, basename="institutions")
router.register("modules", views.ModuleViewSet, basename="modules")
router.register("screens", views.ScreenViewSet, basename="screens")
router.register("role-rights", views.RoleRightsViewSet, basename="role-rights")
router.register("audit-logs", views.AuditLogViewSet, basename="audit-logs")
router.register("notification-logs", views.NotificationLogViewSet, basename="notification-logs")
router.register("units", views.UnitViewSet, basename="units")
router.register("expense-heads", views.ExpenseHeadViewSet, basename="expense-heads")
router.register("payment-heads", views.PaymentHeadViewSet, basename="payment-heads")
router.register("receipt-heads", views.ReceiptHeadViewSet, basename="receipt-heads")

urlpatterns = [path("", include(router.urls))]
