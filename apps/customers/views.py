from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone
from django.db.models import Count, Q, Sum
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed, ValidationError
from rest_framework.response import Response

from apps.common.constants import BookingStatus, OrderStatus
from apps.common.viewsets import ScopedModelViewSet

from . import services
from .models import Booking, Customer
from .serializers import BookingHistorySerializer, BookingSerializer, BookingStatusSerializer, CustomerSerializer


class CustomerViewSet(ScopedModelViewSet):
    queryset = Customer.objects.select_related("default_inst")
    serializer_class = CustomerSerializer
    screen_path = "/customers"
    tenant_field = "tenant_id"
    customer_field = "customer_id"
    audit_entity = "customer"
    audit_label_field = "customer_name"
    search_fields = ["customer_name", "mobile", "whatsapp_no", "email", "street", "landmark"]
    filter_columns = ["active", "default_inst_id", "mobile"]
    ordering_fields = ["customer_id", "customer_name", "created_at"]

    @action(detail=True, methods=["get"])
    def summary(self, request, pk=None):
        """Order totals and outstanding balance for one customer."""
        from apps.operations.models import Order

        customer = self.get_object()
        orders = Order.objects.filter(customer=customer).exclude(status=OrderStatus.CANCELLED)
        agg = orders.aggregate(order_count=Count("order_id"), total_billed=Sum("total_due"),
                               total_paid=Sum("advance"), outstanding=Sum("balance"),
                               open_orders=Count("order_id", filter=~Q(status=OrderStatus.DELIVERED)))
        recent = list(orders.order_by("-order_id").values(
            "order_id", "order_no", "order_date", "status", "payment_status", "total_due", "balance")[:10])
        return Response({"customer_id": customer.customer_id, **{k: v or 0 for k, v in agg.items()},
                         "recent_orders": recent})


class BookingViewSet(ScopedModelViewSet):
    queryset = Booking.objects.select_related("customer", "inst", "assigned_driver", "assigned_vehicle").prefetch_related("history")
    serializer_class = BookingSerializer
    screen_path = "/bookings"
    tenant_field = "tenant_id"
    inst_field = "inst_id"
    customer_field = "customer_id"
    driver_field = "assigned_driver_id"
    audit_entity = "booking"
    search_fields = ["customer__customer_name", "customer__mobile", "pickup_address", "landmark", "zone", "street"]
    filter_columns = ["status", "customer_id", "assigned_driver_id", "active"]
    date_range_columns = ["booking_date"]
    ordering_fields = ["booking_id", "booking_date", "booking_time", "status"]
    screen_actions = {"set_status": "edit", "history": "view", "reminders": "view"}
    # bookings are marked picked up only on the Pickup screen (PickupViewSet)
    allow_picked_up = False
    OPEN_STATUSES = [BookingStatus.REQUESTED, BookingStatus.CONFIRMED, BookingStatus.ASSIGNED]

    @action(detail=False, methods=["get"])
    def reminders(self, request):
        """Pickups not collected yet whose pickup time is within ?lead= minutes (default 30) or already past
        (up to ?days= days back, default 7), soonest first. Drivers get only their own."""
        try:
            lead = max(0, min(int(request.query_params.get("lead", 30)), 24 * 60))
            days = max(0, min(int(request.query_params.get("days", 7)), 30))
        except ValueError:
            raise ValidationError({"lead": "Must be a number of minutes."})
        now = timezone.localtime()
        until = now + timedelta(minutes=lead)
        qs = self.get_queryset().filter(active=True, status__in=self.OPEN_STATUSES,
                                        booking_date__gte=now.date() - timedelta(days=days),
                                        booking_date__lte=until.date()).order_by("booking_date", "booking_time")
        out = []
        tz = timezone.get_current_timezone()
        for b in qs[:200]:
            when = timezone.make_aware(datetime.combine(b.booking_date, b.booking_time), tz)
            if when > until:
                continue
            minutes = int((when - now).total_seconds() // 60)
            out.append({"booking_id": b.booking_id, "customer_name": b.customer.customer_name,
                        "customer_mobile": b.customer.mobile, "booking_date": b.booking_date,
                        "booking_time": b.booking_time, "status": b.status, "pickup_address": b.pickup_address,
                        "landmark": b.landmark, "driver_name": getattr(b.assigned_driver, "driver_name", None),
                        "minutes": minutes, "overdue": minutes < 0})
        return Response({"now": now, "lead": lead, "reminders": out})

    def scope_values(self):
        user = self.request.user
        if user.is_customer:
            # Customers book for themselves; branch defaults to their home branch.
            customer = Customer.objects.get(pk=user.customer_id)
            inst_id = self.request.data.get("inst_id") or customer.default_inst_id
            if not inst_id:
                raise ValidationError({"inst_id": "Select a branch."})
            return {"tenant_id": user.tenant_id, "inst_id": int(inst_id), "customer": customer}
        return super().scope_values()

    @transaction.atomic
    def perform_create(self, serializer):
        super().perform_create(serializer)
        booking = serializer.instance
        booking.status = BookingStatus.REQUESTED
        booking.save(update_fields=["status"])
        services.add_booking_history(booking, BookingStatus.REQUESTED, self.request.user, "Pickup requested")

    @extend_schema(request=BookingStatusSerializer, responses=BookingSerializer)
    @action(detail=True, methods=["post"], url_path="status")
    def set_status(self, request, pk=None):
        from apps.operations.models import Driver, Vehicle

        booking = self.get_object()
        s = BookingStatusSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if d["status"] == BookingStatus.PICKED_UP and not self.allow_picked_up:
            raise ValidationError({"status": "Mark the booking as picked up on the Pickup screen."})
        driver = Driver.objects.filter(pk=d.get("assigned_driver_id")).first() if d.get("assigned_driver_id") else booking.assigned_driver
        vehicle = Vehicle.objects.filter(pk=d.get("assigned_vehicle_id")).first() if d.get("assigned_vehicle_id") else booking.assigned_vehicle
        services.change_booking_status(booking, request.user, d["status"], d.get("note"), driver, vehicle,
                                       d.get("assigned_date"), d.get("assigned_time"), d.get("collected_on"),
                                       d.get("collected_time"), d.get("given_by"))
        # history was prefetched before this change: drop it so the new entry is included
        getattr(booking, "_prefetched_objects_cache", {}).pop("history", None)
        return Response(self.get_serializer(booking).data)

    @extend_schema(responses=BookingHistorySerializer(many=True))
    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        booking = self.get_object()
        return Response(BookingHistorySerializer(booking.history.all(), many=True).data)


class AssignDriverViewSet(BookingViewSet):
    """Assign Drivers screen: pickup bookings waiting for (or already given) a driver.
    Only listing, reading and assigning are allowed here – bookings are created and cancelled on the Bookings screen."""

    screen_path = "/assign-drivers"
    http_method_names = ["get", "post", "head", "options"]
    screen_actions = {"set_status": "edit", "history": "view"}
    OPEN = [BookingStatus.REQUESTED, BookingStatus.CONFIRMED, BookingStatus.ASSIGNED]

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == "list" and not self.request.query_params.get("status"):
            qs = qs.filter(status__in=self.OPEN)
        return qs

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST", detail="Create bookings on the Bookings screen.")

    @extend_schema(request=BookingStatusSerializer, responses=BookingSerializer)
    @action(detail=True, methods=["post"], url_path="status")
    def set_status(self, request, pk=None):
        if request.data.get("status") != BookingStatus.ASSIGNED:
            raise ValidationError({"status": "This screen can only assign a driver."})
        if not request.data.get("assigned_driver_id"):
            raise ValidationError({"assigned_driver_id": "Select a driver."})
        return super().set_status(request, pk)


class PickupViewSet(BookingViewSet):
    """Pickup screen (PICKUP & DELIVERY): bookings assigned to a driver (waiting to be collected) and
    bookings already picked up. Only listing, reading and marking as picked up are allowed here.
    Drivers see only their own pickups."""

    screen_path = "/pickups"
    ordering_fields = ["booking_id", "booking_date", "booking_time", "status", "collected_on"]
    allow_picked_up = True
    http_method_names = ["get", "post", "head", "options"]
    screen_actions = {"set_status": "edit", "history": "view"}

    def get_queryset(self):
        # assigned (to collect) and picked up; requested / confirmed / cancelled never show here.
        # Marking picked up still needs an ASSIGNED booking (the status workflow refuses the rest).
        return super().get_queryset().filter(status__in=[BookingStatus.ASSIGNED, BookingStatus.PICKED_UP])

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST", detail="Create bookings on the Booking screen.")

    @extend_schema(request=BookingStatusSerializer, responses=BookingSerializer)
    @action(detail=True, methods=["post"], url_path="status")
    def set_status(self, request, pk=None):
        if request.data.get("status") != BookingStatus.PICKED_UP:
            raise ValidationError({"status": "This screen can only mark a booking as picked up."})
        missing = {f: msg for f, msg in (("collected_on", "Enter the pickup date."),
                                          ("collected_time", "Enter the pickup time."),
                                          ("given_by", "Enter who handed over the clothes."))
                   if not str(request.data.get(f) or "").strip()}
        if missing:
            raise ValidationError(missing)
        return super().set_status(request, pk)
