from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .reports import views as report_views
from .views import catalog, credit, dashboard, finance, fleet, inventory, lookups, orders

router = DefaultRouter()
router.register("items", catalog.ItemViewSet, basename="items")
router.register("service-types", catalog.ServiceTypeViewSet, basename="service-types")
router.register("prices", catalog.ItemServicePriceViewSet, basename="prices")
router.register("drivers", fleet.DriverViewSet, basename="drivers")
router.register("vehicles", fleet.VehicleViewSet, basename="vehicles")
router.register("orders", orders.OrderViewSet, basename="orders")
router.register("collections", orders.CollectionViewSet, basename="collections")
router.register("customer-invoices", credit.CustomerInvoiceViewSet, basename="customer-invoices")
router.register("driver-commissions", credit.DriverCommissionViewSet, basename="driver-commissions")
router.register("deliveries", orders.DeliveryViewSet, basename="deliveries")
router.register("materials", inventory.MaterialViewSet, basename="materials")
router.register("suppliers", inventory.SupplierViewSet, basename="suppliers")
router.register("purchases", inventory.PurchaseViewSet, basename="purchases")
router.register("distributions", inventory.DistributionViewSet, basename="distributions")
router.register("stock", inventory.StockViewSet, basename="stock")
router.register("stock-transactions", inventory.StockTransactionViewSet, basename="stock-transactions")
router.register("supplier-payments", inventory.SupplierPaymentViewSet, basename="supplier-payments")
router.register("expenses", finance.DailyExpenseViewSet, basename="expenses")
router.register("daily-payments", finance.DailyPaymentViewSet, basename="daily-payments")
router.register("daily-receipts", finance.DailyReceiptViewSet, basename="daily-receipts")

urlpatterns = [
    path("dashboard/", dashboard.DashboardView.as_view(), name="dashboard"),
    path("reports/summary/", dashboard.ReportSummaryView.as_view(), name="report-summary"),
    path("reports/catalog/", report_views.ReportCatalogView.as_view(), name="report-catalog"),
    path("reports/<slug:code>/pdf/", report_views.ReportPdfView.as_view(), name="report-pdf"),
    path("lookups/<slug:name>/", lookups.LookupView.as_view(), name="lookups"),
    path("", include(router.urls)),
]
