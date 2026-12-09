from django.db.models import Count, Prefetch, Sum
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from apps.common.exceptions import BusinessRuleError
from apps.common.tenancy import resolve_inst_id, resolve_tenant_id, scope_queryset
from apps.customers.models import Booking, Customer

from .. import serializers as s
from ..models import Collection, Delivery, Driver, Order, Vehicle
from ..reports.receipt import render_payment_receipt, render_receipt
from ..reports import whatsapp
from ..services import credit as credit_svc
from ..services import orders as svc


class ScopedReadMixin:
    tenant_field = "tenant_id"
    inst_field = "inst_id"
    customer_field = None
    driver_field = None

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        qs = scope_queryset(qs, user, tenant_field=self.tenant_field, inst_field=self.inst_field,
                            customer_field=self.customer_field, driver_field=self.driver_field)
        params = self.request.query_params
        if user.is_super_admin and params.get("tenant_id"):
            qs = qs.filter(tenant_id=params["tenant_id"])
        if params.get("inst_id"):
            qs = qs.filter(inst_id=params["inst_id"])
        return qs


class OrderViewSet(ScopedReadMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """customer_orders with its lines, history, payments and deliveries."""

    queryset = Order.objects.select_related("customer", "inst")
    screen_path = "/orders"
    customer_field = "customer_id"
    search_fields = ["order_no", "tag_code", "customer__customer_name", "customer__mobile"]
    filter_columns = ["status", "payment_status", "customer_id", "service_mode", "booking_id"]
    date_range_columns = ["order_date", "delivery_on"]
    ordering_fields = ["order_id", "order_date", "total_due", "balance", "status", "delivery_on"]
    screen_actions = {"set_status": "edit", "collect": "add", "update_items": "edit", "board": "view",
                      "receipt": "view", "whatsapp": "view", "bulk_status": "edit", "credit": "add",
                      "previous_balance": "view"}

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action in ("retrieve", "receipt", "whatsapp"):
            qs = qs.prefetch_related("details__item", "details__service_type", "history",
                                     Prefetch("collections", queryset=Collection.objects.select_related("customer", "inst")),
                                     Prefetch("deliveries", queryset=Delivery.objects.select_related(
                                         "driver", "vehicle", "inst", "order__customer")))
        return qs

    def get_serializer_class(self):
        return s.OrderDetailViewSerializer if self.action == "retrieve" else s.OrderListSerializer

    def _detail(self, order):
        return s.OrderDetailViewSerializer(self.get_queryset().get(pk=order.pk) if self.action != "retrieve" else order,
                                           context=self.get_serializer_context()).data

    def _get_scoped(self, model, pk, **extra):
        if pk is None:
            return None
        obj = scope_queryset(model.objects.filter(pk=pk, **extra), self.request.user,
                             inst_field=None, customer_field="customer_id" if model is Customer else None).first()
        if obj is None:
            raise NotFound(f"{model.__name__} {pk} not found.")
        return obj

    @extend_schema(request=s.OrderCreateSerializer, responses=s.OrderDetailViewSerializer)
    def create(self, request):
        data = s.OrderCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        user = request.user
        customer_id = user.customer_id if user.is_customer else d["customer_id"]
        customer = self._get_scoped(Customer, customer_id)
        tenant_id = resolve_tenant_id(user, d.get("tenant_id") or (customer.tenant_id if user.is_super_admin else None))
        inst_id = resolve_inst_id(user, tenant_id, d.get("inst_id") or (customer.default_inst_id if user.is_customer else None))
        booking = self._get_scoped(Booking, d.get("booking_id"))
        order, created = svc.create_order(
            user, tenant_id=tenant_id, inst_id=inst_id, customer=customer, items=d["items"], booking=booking,
            order_date=d.get("order_date"), service_mode=d["service_mode"], delivery_on=d.get("delivery_on"),
            idempotency_key=d.get("idempotency_key") or None, payment=d.get("payment"))
        return Response(self._detail(order), status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=s.OrderUpdateSerializer, responses=s.OrderDetailViewSerializer)
    @action(detail=True, methods=["put"], url_path="items")
    def update_items(self, request, pk=None):
        order = self.get_object()
        data = s.OrderUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        order = svc.update_order_items(request.user, order, data.validated_data["items"],
                                       data.validated_data.get("delivery_on"))
        return Response(self._detail(order))

    @extend_schema(request=s.OrderStatusSerializer, responses=s.OrderDetailViewSerializer)
    @action(detail=True, methods=["post"], url_path="status")
    def set_status(self, request, pk=None):
        order = self.get_object()
        data = s.OrderStatusSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        order = svc.change_status(request.user, order, data.validated_data["status"], data.validated_data.get("note"))
        return Response(self._detail(order))

    @extend_schema(request=s.PaymentInputSerializer, responses=s.OrderDetailViewSerializer)
    @action(detail=True, methods=["post"])
    def collect(self, request, pk=None):
        order = self.get_object()
        data = s.PaymentInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        svc.collect_payment(request.user, order, d["amount"], d["tran_type"], d.get("tran_ref"),
                            d.get("idempotency_key") or None, discount=d.get("discount") or 0)
        return Response(self._detail(order))

    @extend_schema(request=s.PutOnCreditSerializer, responses=s.OrderDetailViewSerializer)
    @action(detail=True, methods=["post"])
    def credit(self, request, pk=None):
        """Collect with mode Credit: the unpaid balance goes on the customer's account (act_customer_invoices)."""
        order = self.get_object()
        data = s.PutOnCreditSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        credit_svc.create_invoice(request.user, order, data.validated_data.get("due_date"),
                                  (data.validated_data.get("notes") or "").strip() or None)
        return Response(self._detail(order))

    @extend_schema(request=s.OrderBulkStatusSerializer, responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["post"], url_path="bulk-status")
    def bulk_status(self, request):
        """Move several orders to one status. Each order is checked and saved on its own:
        the ones that cannot move are reported back with the reason, the rest are updated."""
        data = s.OrderBulkStatusSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        ids = list(dict.fromkeys(d["order_ids"]))
        orders = {o.order_id: o for o in self.get_queryset().filter(pk__in=ids)}
        updated, failed = [], []
        for oid in ids:
            order = orders.get(oid)
            if order is None:
                failed.append({"order_id": oid, "order_no": None, "error": "Order not found."})
                continue
            try:
                svc.change_status(request.user, order, d["status"], d.get("note") or None)
                updated.append({"order_id": oid, "order_no": order.order_no})
            except BusinessRuleError as e:
                failed.append({"order_id": oid, "order_no": order.order_no, "error": str(e.detail if hasattr(e, "detail") else e)})
        return Response({"status": d["status"], "updated": updated, "failed": failed})

    @extend_schema(responses={(200, "application/pdf"): OpenApiResponse(OpenApiTypes.BINARY)},
                   parameters=[OpenApiParameter("download", bool)])
    @action(detail=True, methods=["get"])
    def receipt(self, request, pk=None):
        """80 mm thermal-printer receipt (PDF) with header, items, total, advance and balance."""
        order = self.get_object()
        pdf = render_receipt(order, request.user.user_full_name or request.user.username)
        disposition = "attachment" if request.query_params.get("download") in ("1", "true") else "inline"
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = f'{disposition}; filename="receipt_{order.order_no}.pdf"'
        resp["Cache-Control"] = "no-store"
        return resp

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def whatsapp(self, request, pk=None):
        """Send on WhatsApp: the order receipt as text, with a wa.me link to the customer's WhatsApp number."""
        order = self.get_object()
        return Response(whatsapp.share(order.customer, whatsapp.order_message(order)))

    @extend_schema(responses=OpenApiTypes.OBJECT, parameters=[OpenApiParameter("customer_id", int, required=True)])
    @action(detail=False, methods=["get"], url_path="previous-balance")
    def previous_balance(self, request):
        """What the customer still owes on earlier orders (not cancelled, balance above zero), shown on the new sale
        screen once the customer is chosen. The same figure the receipts print as Previous balance."""
        try:
            customer_id = int(request.query_params.get("customer_id") or 0)
        except ValueError:
            customer_id = 0
        if not customer_id:
            raise BusinessRuleError("customer_id is required.")
        customer = self._get_scoped(Customer, customer_id)
        agg = (Order.objects.filter(customer_id=customer.customer_id, balance__gt=0).exclude(status="CANCELLED")
               .aggregate(n=Count("order_id"), total=Sum("balance")))
        return Response({"customer_id": customer.customer_id, "count": agg["n"] or 0, "total": agg["total"] or 0})

    @action(detail=False, methods=["get"])
    def board(self, request):
        """Open orders grouped by status (kanban board)."""
        qs = self.filter_queryset(self.get_queryset()).exclude(status__in=["DELIVERED", "CANCELLED"])[:300]
        data = s.OrderListSerializer(qs, many=True, context=self.get_serializer_context()).data
        columns = {}
        for row in data:
            columns.setdefault("COLLECTED_TAGGED" if row["status"] == "RECEIVED" else row["status"], []).append(row)
        return Response(columns)


class CollectionViewSet(ScopedReadMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin,
                        viewsets.GenericViewSet):
    queryset = Collection.objects.select_related("order", "customer", "inst")
    serializer_class = s.CollectionSerializer
    screen_path = "/collections"
    customer_field = "customer_id"
    screen_actions = {"receipt": "view", "whatsapp": "view"}
    search_fields = ["receipt_no", "order__order_no", "customer__customer_name", "tran_ref"]
    filter_columns = ["tran_type", "order_id", "customer_id", "active"]
    date_range_columns = ["business_date"]
    ordering_fields = ["collection_id", "collected_date", "collected_amount"]

    @extend_schema(request=s.CollectionCreateSerializer, responses=s.CollectionSerializer)
    def create(self, request):
        data = s.CollectionCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        order = scope_queryset(Order.objects.filter(pk=d["order_id"]), request.user).first()
        if order is None:
            raise NotFound("Order not found.")
        col = svc.collect_payment(request.user, order, d["amount"], d["tran_type"], d.get("tran_ref"),
                                  d.get("idempotency_key") or None, discount=d.get("discount") or 0)
        return Response(s.CollectionSerializer(col, context={"request": request}).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        svc.void_collection(self.request.user, instance)

    @extend_schema(request=s.PutOnCreditSerializer, responses=s.CustomerInvoiceSerializer)
    @action(detail=False, methods=["post"])
    def credit(self, request):
        """Payments screen (and drivers on delivery): mode Credit puts the order's balance on the customer's account."""
        data = s.PutOnCreditSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        order = scope_queryset(Order.objects.filter(pk=d.get("order_id")), request.user).first()
        if order is None:
            raise NotFound("Order not found.")
        inv = credit_svc.create_invoice(request.user, order, d.get("due_date"), (d.get("notes") or "").strip() or None)
        return Response(s.CustomerInvoiceSerializer(inv, context={"request": request}).data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={(200, "application/pdf"): OpenApiResponse(OpenApiTypes.BINARY)},
                   parameters=[OpenApiParameter("download", bool)])
    @action(detail=True, methods=["get"])
    def receipt(self, request, pk=None):
        """80 mm thermal-printer invoice receipt (PDF) for one collection, with the order's items."""
        col = self.get_object()
        order = Order.objects.select_related("customer", "inst").prefetch_related(
            "collections", "details__item", "details__service_type").get(pk=col.order_id)
        col.order = order
        pdf = render_payment_receipt(col, request.user.user_full_name or request.user.username)
        disposition = "attachment" if request.query_params.get("download") in ("1", "true") else "inline"
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = f'{disposition}; filename="invoice_receipt_{col.receipt_no}.pdf"'
        resp["Cache-Control"] = "no-store"
        return resp

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def whatsapp(self, request, pk=None):
        """Send on WhatsApp: the invoice receipt as text, with a wa.me link to the customer's WhatsApp number."""
        col = self.get_object()
        col.order = Order.objects.select_related("customer", "inst").prefetch_related(
            "collections", "details__item", "details__service_type").get(pk=col.order_id)
        return Response(whatsapp.share(col.order.customer, whatsapp.payment_message(col)))


class DeliveryViewSet(ScopedReadMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = Delivery.objects.select_related("order", "order__customer", "driver", "vehicle", "inst")
    serializer_class = s.DeliverySerializer
    screen_path = "/deliveries"
    driver_field = "driver_id"
    search_fields = ["order__order_no", "order__customer__customer_name", "received_by_name", "notes"]
    filter_columns = ["delivery_status", "driver_id", "vehicle_id", "order_id", "active"]
    ordering_fields = ["delivery_id", "created_at", "delivered_at", "assigned_date"]
    date_range_columns = ["created_at__date"]  # ?created_at_from=&created_at_to=
    screen_actions = {"set_status": "edit", "history": "view", "ready": "view"}

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.is_customer:
            qs = qs.filter(order__customer_id=self.request.user.customer_id)
        return qs

    @extend_schema(request=s.DeliveryCreateSerializer, responses=s.DeliverySerializer)
    def create(self, request):
        data = s.DeliveryCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        user = request.user
        order = scope_queryset(Order.objects.filter(pk=d["order_id"]), user).first()
        if order is None:
            raise NotFound("Order not found.")
        driver = Driver.objects.filter(pk=d.get("driver_id")).first() if d.get("driver_id") else None
        vehicle = Vehicle.objects.filter(pk=d.get("vehicle_id")).first() if d.get("vehicle_id") else None
        delivery = svc.save_delivery(user, order, driver=driver, vehicle=vehicle,
                                     delivery_status=d["delivery_status"],
                                     received_by_name=d.get("received_by_name"), notes=d.get("notes"),
                                     assigned_date=d.get("assigned_date"), assigned_time=d.get("assigned_time"))
        return Response(s.DeliverySerializer(delivery, context={"request": request}).data,
                        status=status.HTTP_201_CREATED)

    @extend_schema(request=s.DeliveryStatusSerializer, responses=s.DeliverySerializer)
    @action(detail=True, methods=["post"], url_path="status")
    def set_status(self, request, pk=None):
        delivery = self.get_object()
        data = s.DeliveryStatusSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        d = data.validated_data
        svc.change_delivery_status(request.user, delivery, d["delivery_status"], d.get("note"),
                                   (d.get("received_by_name") or "").strip() or None, d.get("delivered_at"))
        return Response(self.get_serializer(delivery).data)

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        return Response(s.DeliveryHistorySerializer(self.get_object().history.all(), many=True).data)

    @action(detail=False, methods=["get"])
    def ready(self, request):
        """Orders waiting for delivery (READY_TO_DELIVER / PAYMENTS_DONE)."""
        qs = scope_queryset(Order.objects.select_related("customer", "inst"), request.user, inst_field="inst_id") \
            .filter(status__in=["READY_TO_DELIVER", "PAYMENTS_DONE"]).order_by("delivery_on", "order_id")[:200]
        return Response(s.OrderListSerializer(qs, many=True, context={"request": request}).data)
