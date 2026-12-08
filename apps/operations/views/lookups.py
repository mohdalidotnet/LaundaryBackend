"""Lightweight, tenant-scoped option lists for dropdowns. Requires authentication only."""
from django.db.models import Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Role
from apps.administration.models import (
    ExpenseHead, Institution, Module, PaymentHead, ReceiptHead, Screen, Tenant, Unit,
)
from apps.common.constants import (
    SERVICE_MODES, TRAN_TYPES, USER_STATUSES, BookingStatus, DeliveryStatus, OrderStatus,
)
from apps.common.tenancy import scope_queryset
from apps.customers.models import Customer

from ..models import Driver, Item, Material, Purchase, ServiceType, Supplier, Vehicle

# name -> (queryset factory, value field, label builder, scoping kwargs, search fields)
LOOKUPS = {
    "tenants": (lambda: Tenant.objects.filter(active=True), "tenant_id", lambda o: o.tenant_name,
                {"tenant_field": "tenant_id", "inst_field": None}, ["tenant_name"]),
    "branches": (lambda: Institution.objects.filter(active=True), "inst_id", lambda o: o.inst_name,
                 {"inst_field": None}, ["inst_name"]),
    "customers": (lambda: Customer.objects.filter(active=True), "customer_id",
                  lambda o: f"{o.customer_name} · {o.mobile}", {"inst_field": None, "customer_field": "customer_id"},
                  ["customer_name", "mobile"]),
    "items": (lambda: Item.objects.filter(active=True), "item_id", lambda o: o.item_name,
              {"inst_field": None}, ["item_name", "item_code"]),
    "service-types": (lambda: ServiceType.objects.filter(active=True), "service_type_id",
                      lambda o: o.service_type_name, {"inst_field": None}, ["service_type_name"]),
    "drivers": (lambda: Driver.objects.filter(active=True), "driver_id", lambda o: o.driver_name,
                {"inst_field": "inst_id"}, ["driver_name"]),
    "vehicles": (lambda: Vehicle.objects.filter(active=True), "vehicle_id",
                 lambda o: f"{o.vehicle_name} ({o.vehicle_no})", {"inst_field": "inst_id"}, ["vehicle_no"]),
    "materials": (lambda: Material.objects.filter(active=True), "material_id", lambda o: o.material_name,
                  {"inst_field": None}, ["material_name"]),
    "suppliers": (lambda: Supplier.objects.filter(active=True), "supplier_id", lambda o: o.supplier_name,
                  {"inst_field": None}, ["supplier_name"]),
    "open-purchases": (lambda: Purchase.objects.filter(active=True, balance__gt=0).select_related("supplier"),
                       "purchase_id", lambda o: f"#{o.purchase_id} {o.supplier.supplier_name} – due {o.balance}",
                       {"inst_field": "inst_id"}, ["supplier_reference_no"]),
    "units": (lambda: Unit.objects.filter(active=True), "unit_id", lambda o: o.unit_name, None, ["unit_name"]),
    "expense-heads": (lambda: ExpenseHead.objects.filter(active=True), "expense_head_id",
                      lambda o: f"{o.expense_code} – {o.expense_desc}", None, ["expense_desc"]),
    "payment-heads": (lambda: PaymentHead.objects.filter(active=True), "payment_head_id",
                      lambda o: f"{o.payment_code} – {o.payment_desc}", None, ["payment_desc"]),
    "receipt-heads": (lambda: ReceiptHead.objects.filter(active=True), "receipt_head_id",
                      lambda o: f"{o.receipt_code} – {o.receipt_desc}", None, ["receipt_desc"]),
    "roles": (lambda: Role.objects.filter(active=True), "role_id", lambda o: o.role_code, None, ["role_code"]),
    "modules": (lambda: Module.objects.filter(active=True), "mod_id", lambda o: o.mod_name, None, ["mod_name"]),
    "screens": (lambda: Screen.objects.filter(active=True), "screen_id", lambda o: o.screen_name, None,
                ["screen_name"]),
}

ENUMS = {
    "order-statuses": OrderStatus.ALL, "booking-statuses": BookingStatus.ALL,
    "delivery-statuses": DeliveryStatus.ALL, "tran-types": TRAN_TYPES, "service-modes": SERVICE_MODES,
    "user-statuses": USER_STATUSES, "payment-statuses": ["UNPAID", "PARTIAL", "PAID"],
}


class LookupView(APIView):
    """GET /api/lookups/<name>/?q=&tenant_id= → [{value, label}]"""

    @extend_schema(responses=OpenApiTypes.OBJECT, tags=["lookups"], parameters=[
        OpenApiParameter("q", str), OpenApiParameter("tenant_id", int), OpenApiParameter("limit", int)])
    def get(self, request, name):
        if name in ENUMS:
            return Response([{"value": v, "label": v.replace("_", " ").title()} for v in ENUMS[name]])
        if name not in LOOKUPS:
            raise NotFound(f"Unknown lookup '{name}'.")
        factory, value_field, label, scope, search = LOOKUPS[name]
        qs = factory()
        user = request.user
        if scope is not None:
            qs = scope_queryset(qs, user, **scope)
            if user.is_super_admin and request.query_params.get("tenant_id") and name != "tenants":
                qs = qs.filter(tenant_id=request.query_params["tenant_id"])
        q = request.query_params.get("q")
        if q:
            cond = Q()
            for f in search:
                cond |= Q(**{f"{f}__icontains": q})
            qs = qs.filter(cond)
        limit = min(int(request.query_params.get("limit", 200) or 200), 500)
        return Response([{"value": getattr(o, value_field), "label": label(o),
                          **({"tenant_id": o.tenant_id} if hasattr(o, "tenant_id") else {}),
                          **({"inst_id": o.inst_id} if name in ("drivers", "vehicles", "branches") else {}),
                          **({"customer_nature": o.customer_nature} if name == "customers" else {})}
                         for o in qs[:limit]])
