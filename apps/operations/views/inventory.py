from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from apps.administration.models import Unit
from apps.common.tenancy import resolve_inst_id, resolve_tenant_id, scope_queryset
from apps.common.viewsets import ScopedModelViewSet

from .. import serializers as s
from ..models import (
    Material, MaterialDistribution, MaterialStock, Purchase, StockTransaction, Supplier, SupplierPayment,
)
from ..services import inventory as svc
from .orders import ScopedReadMixin


def _scoped_get(model, pk, user, **kw):
    obj = scope_queryset(model.objects.filter(pk=pk), user, inst_field=kw.get("inst_field")).first()
    if obj is None:
        raise NotFound(f"{model.__name__} {pk} not found.")
    return obj


class MaterialViewSet(ScopedModelViewSet):
    queryset = Material.objects.all()
    serializer_class = s.MaterialSerializer
    screen_path = "/inventory"
    audit_entity = "material"
    audit_label_field = "material_name"
    search_fields = ["material_name", "local_name"]
    filter_columns = ["active"]


class SupplierViewSet(ScopedModelViewSet):
    queryset = Supplier.objects.all()
    serializer_class = s.SupplierSerializer
    screen_path = "/suppliers"
    audit_entity = "supplier"
    audit_label_field = "supplier_name"
    search_fields = ["supplier_name", "contact_person", "mobile", "email", "tax_no"]
    filter_columns = ["active"]
    ordering_fields = ["supplier_id", "supplier_name", "created_at"]


class PurchaseViewSet(ScopedReadMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin,
                      viewsets.GenericViewSet):
    queryset = Purchase.objects.select_related("supplier", "inst").prefetch_related(
        "details__material", "details__unit")
    serializer_class = s.PurchaseSerializer
    screen_path = "/inventory"
    search_fields = ["supplier__supplier_name", "supplier_reference_no"]
    filter_columns = ["supplier_id", "active"]
    date_range_columns = ["purchase_date"]
    ordering_fields = ["purchase_id", "purchase_date", "total_amount", "balance"]

    @extend_schema(request=s.PurchaseCreateSerializer, responses=s.PurchaseSerializer)
    def create(self, request):
        data = s.PurchaseCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        user = request.user
        supplier = _scoped_get(Supplier, d["supplier_id"], user)
        tenant_id = resolve_tenant_id(user, d.get("tenant_id") or (supplier.tenant_id if user.is_super_admin else None))
        inst_id = resolve_inst_id(user, tenant_id, d.get("inst_id"))
        lines = []
        for row in d["details"]:
            material = _scoped_get(Material, row["material_id"], user)
            unit = Unit.objects.filter(pk=row["unit_id"], active=True).first()
            if unit is None:
                raise NotFound(f"Unit {row['unit_id']} not found.")
            lines.append({"material": material, "unit": unit, "quantity": row["quantity"], "rate": row["rate"]})
        purchase = svc.create_purchase(user, tenant_id=tenant_id, inst_id=inst_id, supplier=supplier,
                                       purchase_date=d["purchase_date"],
                                       supplier_reference_no=d.get("supplier_reference_no"), lines=lines)
        return Response(self.get_serializer(self.get_queryset().get(pk=purchase.pk)).data,
                        status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        svc.delete_purchase(self.request.user, instance)


class DistributionViewSet(ScopedReadMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                          mixins.CreateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    queryset = MaterialDistribution.objects.select_related("material", "unit", "inst")
    serializer_class = s.DistributionSerializer
    screen_path = "/inventory"
    search_fields = ["material__material_name"]
    filter_columns = ["material_id", "active"]
    date_range_columns = ["distributed_date"]
    ordering_fields = ["dist_id", "distributed_date", "quantity"]

    def perform_create(self, serializer):
        user = self.request.user
        d = serializer.validated_data
        tenant_id = resolve_tenant_id(user, self.request.data.get("tenant_id") or
                                      (d["material"].tenant_id if user.is_super_admin else None))
        inst_id = resolve_inst_id(user, tenant_id, self.request.data.get("inst_id"))
        serializer.instance = svc.create_distribution(user, tenant_id=tenant_id, inst_id=inst_id,
                                                      material=d["material"], unit=d["unit"],
                                                      quantity=d["quantity"], distributed_date=d["distributed_date"])

    def perform_destroy(self, instance):
        svc.delete_distribution(self.request.user, instance)


class StockViewSet(ScopedReadMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = MaterialStock.objects.select_related("material", "unit", "inst")
    serializer_class = s.StockSerializer
    screen_path = "/inventory"
    search_fields = ["material__material_name", "batch_no"]
    filter_columns = ["material_id", "active"]
    ordering_fields = ["stock_id", "balance", "material__material_name"]


class StockTransactionViewSet(ScopedReadMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = StockTransaction.objects.select_related("material")
    serializer_class = s.StockTransactionSerializer
    screen_path = "/inventory"
    search_fields = ["material__material_name", "reference_type"]
    filter_columns = ["material_id", "txn_type", "reference_type", "reference_id"]
    date_range_columns = ["created_at__date"]


class SupplierPaymentViewSet(ScopedReadMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                             mixins.CreateModelMixin, viewsets.GenericViewSet):
    queryset = SupplierPayment.objects.select_related("supplier", "inst", "purchase")
    serializer_class = s.SupplierPaymentSerializer
    screen_path = ("/suppliers", "/accounts")
    search_fields = ["voucher_no", "supplier__supplier_name", "tran_reference"]
    filter_columns = ["supplier_id", "purchase_id", "tran_type", "active"]
    date_range_columns = ["payment_date"]

    screen_actions = {"open_bills": "view", "pay_bills": "add"}

    def _supplier(self, pk):
        supplier = scope_queryset(Supplier.objects.filter(pk=pk), self.request.user, inst_field=None).first()
        if supplier is None:
            raise NotFound("Supplier not found.")
        return supplier

    @extend_schema(responses=dict)
    @action(detail=False, methods=["get"], url_path="open-bills")
    def open_bills(self, request):
        """Unpaid / part-paid purchases of one supplier (?supplier_id=), oldest first."""
        supplier = self._supplier(request.query_params.get("supplier_id") or 0)
        qs = scope_queryset(Purchase.objects.filter(supplier_id=supplier.supplier_id, active=True, balance__gt=0),
                            request.user).order_by("purchase_date", "purchase_id")
        return Response([{"purchase_id": p.purchase_id, "purchase_date": p.purchase_date,
                          "supplier_reference_no": p.supplier_reference_no, "total_amount": p.total_amount,
                          "paid_amount": p.paid_amount, "balance": p.balance} for p in qs])

    @extend_schema(request=s.SupplierBillPaymentSerializer, responses=dict)
    @action(detail=False, methods=["post"], url_path="pay-bills")
    def pay_bills(self, request):
        """Pay several bills of one supplier at once: {supplier_id, bills: [{purchase_id, amount}], tran_type, …}."""
        data = s.SupplierBillPaymentSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        supplier = self._supplier(d["supplier_id"])
        visible = set(scope_queryset(Purchase.objects.filter(pk__in=[b["purchase_id"] for b in d["bills"]]),
                                     request.user).values_list("purchase_id", flat=True))
        if any(b["purchase_id"] not in visible for b in d["bills"]):
            raise NotFound("Purchase not found.")
        voucher, payments = svc.pay_supplier_bills(
            request.user, tenant_id=supplier.tenant_id, supplier=supplier,
            allocations=[(b["purchase_id"], b["amount"]) for b in d["bills"]], tran_type=d["tran_type"],
            tran_reference=(d.get("tran_reference") or "").strip() or None, payment_date=d.get("payment_date"))
        return Response({"voucher_no": voucher, "total": sum(p.amount for p in payments),
                         "payments": self.get_serializer(payments, many=True).data}, status=status.HTTP_201_CREATED)

    def perform_create(self, serializer):
        user = self.request.user
        d = serializer.validated_data
        supplier = d["supplier"]
        tenant_id = resolve_tenant_id(user, self.request.data.get("tenant_id") or
                                      (supplier.tenant_id if user.is_super_admin else None))
        purchase = d.get("purchase")
        inst_id = purchase.inst_id if purchase else resolve_inst_id(user, tenant_id, self.request.data.get("inst_id"))
        serializer.instance = svc.pay_supplier(user, tenant_id=tenant_id, inst_id=inst_id, supplier=supplier,
                                               purchase=purchase, amount=d["amount"], tran_type=d["tran_type"],
                                               tran_reference=d.get("tran_reference"),
                                               payment_date=d.get("payment_date"))
