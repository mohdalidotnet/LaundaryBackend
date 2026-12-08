"""Customer Collection (credit invoices) and House driver commission screens."""
from datetime import date

from django.db.models import Count, Max, Q, Sum
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.common.constants import CustomerNature, InvoiceStatus
from apps.common.permissions import registered_screen
from apps.common.tenancy import scope_queryset
from apps.customers.models import Customer

from .. import serializers as s
from ..models import CustomerInvoice, DriverCommission
from ..services import credit
from .orders import ScopedReadMixin

OPEN = [InvoiceStatus.OPEN, InvoiceStatus.PARTIAL]


def _customer(request, pk):
    if not pk:
        raise ValidationError({"customer_id": "Choose the customer."})
    customer = scope_queryset(Customer.objects.filter(pk=pk), request.user, inst_field=None,
                              customer_field="customer_id").first()
    if customer is None:
        raise NotFound("Customer not found.")
    return customer


class CustomerInvoiceViewSet(ScopedReadMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                             viewsets.GenericViewSet):
    """act_customer_invoices: orders sold on credit, and the Customer Collection screen that settles them."""

    queryset = CustomerInvoice.objects.select_related("customer", "order", "inst").filter(active=True)
    serializer_class = s.CustomerInvoiceSerializer
    customer_field = "customer_id"
    search_fields = ["invoice_no", "order__order_no", "customer__customer_name", "customer__mobile"]
    filter_columns = ["status", "customer_id"]
    date_range_columns = ["invoice_date"]
    ordering_fields = ["invoice_id", "invoice_date", "balance", "invoice_amount"]
    screen_actions = {"collect": "add", "customers": "view", "ledger": "view"}

    @property
    def screen_path(self):
        return registered_screen("/customer-collections", "/collections")

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("open") in ("1", "true"):
            qs = qs.filter(status__in=OPEN, balance__gt=0)
        return qs

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["get"])
    def customers(self, request):
        """Customers with open credit: number of invoices, outstanding, oldest invoice date."""
        qs = self.filter_queryset(self.get_queryset()).filter(status__in=OPEN, balance__gt=0)
        rows = qs.values("customer_id", "customer__customer_name", "customer__mobile").annotate(
            invoices=Count("invoice_id"), outstanding=Sum("balance"), oldest=Max("invoice_date")
        ).order_by("customer__customer_name")
        return Response([{"customer_id": r["customer_id"], "customer_name": r["customer__customer_name"],
                          "mobile": r["customer__mobile"], "invoices": r["invoices"],
                          "outstanding": r["outstanding"], "oldest": r["oldest"]} for r in rows])

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["get"])
    def ledger(self, request):
        """Customer ledger (?customer_id=&date_from=&date_to=): Sl no, date, order #, due, collected, running balance."""
        customer = _customer(request, request.query_params.get("customer_id"))
        bounds = {}
        for key in ("date_from", "date_to"):
            raw = request.query_params.get(key)
            if raw:
                try:
                    bounds[key] = date.fromisoformat(raw)
                except ValueError:
                    raise ValidationError({key: "Use YYYY-MM-DD."})
        return Response(credit.customer_ledger(customer, **bounds))

    @extend_schema(request=s.CustomerCollectSerializer, responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["post"])
    def collect(self, request):
        """Receive a payment from a customer against their credit invoices (oldest first, or the ones given)."""
        data = s.CustomerCollectSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        customer = _customer(request, d["customer_id"])
        cols = credit.collect_from_customer(request.user, customer, d["amount"], d["tran_type"], d.get("tran_ref"),
                                            d.get("invoice_ids") or None, d.get("idempotency_key") or None,
                                            discount=d.get("discount") or 0)
        ctx = {"request": request}
        invoices = CustomerInvoice.objects.select_related("customer", "order", "inst").filter(
            order_id__in=[c.order_id for c in cols])
        return Response({"collections": s.CollectionSerializer(cols, many=True, context=ctx).data,
                         "invoices": s.CustomerInvoiceSerializer(invoices, many=True, context=ctx).data},
                        status=status.HTTP_201_CREATED)


class DriverCommissionViewSet(ScopedReadMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                              mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """act_driver_commissions: commission given to house-driver customers for their orders."""

    queryset = DriverCommission.objects.select_related("customer", "inst")
    serializer_class = s.DriverCommissionSerializer
    search_fields = ["voucher_no", "customer__customer_name", "customer__mobile", "tran_ref"]
    filter_columns = ["customer_id", "active", "tran_type"]
    date_range_columns = ["commission_date"]
    ordering_fields = ["commission_id", "commission_date", "commission_amount"]
    screen_actions = {"drivers": "view", "orders": "view"}
    inst_field = None  # a house driver's orders can be at any branch of the tenant

    @property
    def screen_path(self):
        return registered_screen("/driver-commissions", "/collections")

    def _drivers(self):
        return scope_queryset(Customer.objects.filter(customer_nature=CustomerNature.HOUSE_DRIVER),
                              self.request.user, inst_field=None, customer_field="customer_id")

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["get"])
    def drivers(self, request):
        """House-driver customers with their orders since the last commission and the commission given so far."""
        q = (request.query_params.get("search") or "").strip()
        qs = self._drivers().filter(active=True)
        if q:
            qs = qs.filter(Q(customer_name__icontains=q) | Q(mobile__icontains=q))
        out = []
        for c in qs.order_by("customer_name")[:300]:
            out.append({"customer_id": c.customer_id, "customer_name": c.customer_name, "mobile": c.mobile,
                        **credit.commission_summary(c)})
        return Response(out)

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["get"])
    def orders(self, request):
        """Orders of one house driver not yet covered by a commission (?customer_id=)."""
        customer = _customer(request, request.query_params.get("customer_id"))
        qs, last = credit._pending_orders(customer)
        rows = list(qs.values("order_id", "order_no", "order_date", "status", "total_due", "balance")[:500])
        return Response({"customer_id": customer.customer_id, "last_upto_order_id": last, "orders": rows})

    @extend_schema(request=s.DriverCommissionCreateSerializer, responses=s.DriverCommissionSerializer)
    def create(self, request):
        data = s.DriverCommissionCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        customer = _customer(request, d.pop("customer_id"))
        c = credit.give_commission(request.user, customer, **d)
        return Response(self.get_serializer(c).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        credit.void_commission(self.request.user, instance)

