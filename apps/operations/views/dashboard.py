"""Dashboard KPIs and date-range reports computed from the live tables."""
from datetime import date, timedelta

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.dateparse import parse_date
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.constants import BookingStatus, OrderStatus
from apps.common.tenancy import scope_queryset
from apps.customers.models import Booking, Customer

from ..models import Collection, DailyExpense, DailyPayment, DailyReceipt, Delivery, Order, OrderDetail

ZERO = 0


def _scoped(qs, request, *, customer_field=None, driver_field=None, inst=True):
    user = request.user
    qs = scope_queryset(qs, user, inst_field="inst_id" if inst else None, customer_field=customer_field,
                        driver_field=driver_field)
    p = request.query_params
    if user.is_super_admin and p.get("tenant_id"):
        qs = qs.filter(tenant_id=p["tenant_id"])
    if inst and p.get("inst_id"):
        qs = qs.filter(inst_id=p["inst_id"])
    return qs


def _sum(qs, field):
    return qs.aggregate(v=Coalesce(Sum(field), ZERO, output_field=qs.model._meta.get_field(field)))["v"] or 0


def _range(request, default_days=30):
    p = request.query_params
    today = timezone.localdate()
    date_to = parse_date(p.get("date_to") or "") or today
    date_from = parse_date(p.get("date_from") or "") or (date_to - timedelta(days=default_days - 1))
    if date_from > date_to:
        raise ValidationError({"date_from": "date_from must be before date_to."})
    if (date_to - date_from).days > 366:
        raise ValidationError({"date_from": "Range cannot exceed one year."})
    return date_from, date_to


TODAY_MODES = ["CASH", "CARD", "FARWAN", "CHEQUE"]


def _modes_today(qs):
    """Collections by mode today: always Cash, Card, Farwan and Cheque (zero when none), then the discount given."""
    got = {r["tran_type"]: r for r in qs.filter(tran_type__in=TODAY_MODES).values("tran_type")
           .annotate(amount=Sum("collected_amount"), n=Count("collection_id"))}
    rows = [{"tran_type": m, "amount": (got.get(m) or {}).get("amount") or 0, "n": (got.get(m) or {}).get("n") or 0}
            for m in TODAY_MODES]
    disc = qs.filter(discount_amount__gt=0).aggregate(amount=Sum("discount_amount"), n=Count("collection_id"))
    rows.append({"tran_type": "DISCOUNT", "amount": disc["amount"] or 0, "n": disc["n"] or 0})
    return rows


class DashboardView(APIView):
    screen_path = "/dashboard"

    @extend_schema(responses=OpenApiTypes.OBJECT, tags=["dashboard"], parameters=[
        OpenApiParameter("tenant_id", int), OpenApiParameter("inst_id", int)])
    def get(self, request):
        today = timezone.localdate()
        orders = _scoped(Order.objects.all(), request, customer_field="customer_id")
        open_orders = orders.exclude(status__in=OrderStatus.CLOSED)
        collections = _scoped(Collection.objects.filter(active=True), request, customer_field="customer_id")
        bookings = _scoped(Booking.objects.filter(active=True), request, customer_field="customer_id",
                           driver_field="assigned_driver_id")

        status_counts = {r["status"]: r["n"] for r in open_orders.values("status").annotate(n=Count("order_id"))}
        if OrderStatus.RECEIVED in status_counts:
            status_counts[OrderStatus.COLLECTED_TAGGED] = (status_counts.get(OrderStatus.COLLECTED_TAGGED, 0)
                                                           + status_counts.pop(OrderStatus.RECEIVED))
        week_start = today - timedelta(days=13)
        trend_orders = {r["order_date"]: r for r in orders.filter(order_date__gte=week_start)
                        .exclude(status=OrderStatus.CANCELLED).values("order_date")
                        .annotate(n=Count("order_id"), amount=Sum("total_due"))}
        trend_cash = {r["business_date"]: r["amount"] for r in collections.filter(business_date__gte=week_start)
                      .values("business_date").annotate(amount=Sum("collected_amount"))}
        trend = []
        for i in range(14):
            d = week_start + timedelta(days=i)
            trend.append({"date": d.isoformat(), "orders": trend_orders.get(d, {}).get("n", 0),
                          "billed": trend_orders.get(d, {}).get("amount") or 0,
                          "collected": trend_cash.get(d) or 0})

        recent = orders.select_related("customer").order_by("-order_id")[:8]
        user = request.user
        customers_count = None
        if not user.is_customer:
            customers_count = scope_queryset(Customer.objects.filter(active=True), user, inst_field=None).count()

        return Response({
            "today": today.isoformat(),
            "kpis": {
                "orders_today": orders.filter(order_date=today).count(),
                "billed_today": _sum(orders.filter(order_date=today).exclude(status=OrderStatus.CANCELLED), "total_due"),
                "collected_today": _sum(collections.filter(business_date=today), "collected_amount"),
                "open_orders": open_orders.count(),
                "ready_to_deliver": open_orders.filter(status__in=[OrderStatus.READY_TO_DELIVER,
                                                                   OrderStatus.PAYMENTS_DONE]).count(),
                "outstanding_balance": _sum(orders.exclude(status=OrderStatus.CANCELLED), "balance"),
                "pending_pickups": bookings.filter(status__in=[BookingStatus.REQUESTED, BookingStatus.CONFIRMED,
                                                               BookingStatus.ASSIGNED]).count(),
                "active_customers": customers_count,
            },
            "status_counts": status_counts,
            "trend": trend,
            "payment_mix": list(collections.filter(business_date__gte=week_start).values("tran_type")
                                .annotate(amount=Sum("collected_amount"), n=Count("collection_id"))
                                .order_by("-amount")),
            "collections_today": _modes_today(collections.filter(business_date=today)),
            "recent_orders": [{"order_id": o.order_id, "order_no": o.order_no, "customer_name": o.customer.customer_name,
                               "order_date": o.order_date, "status": o.status, "payment_status": o.payment_status,
                               "total_due": o.total_due, "balance": o.balance} for o in recent],
            "upcoming_pickups": list(bookings.filter(status__in=[BookingStatus.REQUESTED, BookingStatus.CONFIRMED,
                                                                 BookingStatus.ASSIGNED])
                                     .order_by("booking_date", "booking_time")
                                     .values("booking_id", "booking_date", "booking_time", "status",
                                             "customer__customer_name", "pickup_address")[:6]),
        })


class ReportSummaryView(APIView):
    screen_path = "/reports"

    @extend_schema(responses=OpenApiTypes.OBJECT, tags=["reports"], parameters=[
        OpenApiParameter("date_from", OpenApiTypes.DATE), OpenApiParameter("date_to", OpenApiTypes.DATE),
        OpenApiParameter("tenant_id", int), OpenApiParameter("inst_id", int)])
    def get(self, request):
        date_from, date_to = _range(request)
        orders = _scoped(Order.objects.filter(order_date__range=(date_from, date_to)), request,
                         customer_field="customer_id").exclude(status=OrderStatus.CANCELLED)
        collections = _scoped(Collection.objects.filter(active=True, business_date__range=(date_from, date_to)),
                              request, customer_field="customer_id")
        expenses = _scoped(DailyExpense.objects.filter(active=True, expense_date__range=(date_from, date_to)), request)
        payments = _scoped(DailyPayment.objects.filter(active=True, payment_date__range=(date_from, date_to)), request)
        receipts = _scoped(DailyReceipt.objects.filter(active=True, receipt_date__range=(date_from, date_to)), request)
        lines = _scoped(OrderDetail.objects.filter(order__order_date__range=(date_from, date_to))
                        .exclude(order__status=OrderStatus.CANCELLED), request)
        deliveries = _scoped(Delivery.objects.filter(active=True, created_at__date__range=(date_from, date_to)),
                             request, driver_field="driver_id")

        daily = {}
        for r in orders.values("order_date").annotate(n=Count("order_id"), billed=Sum("total_due")):
            daily.setdefault(r["order_date"], {"orders": 0, "billed": 0, "collected": 0, "expenses": 0}).update(
                orders=r["n"], billed=r["billed"])
        for r in collections.values("business_date").annotate(v=Sum("collected_amount")):
            daily.setdefault(r["business_date"], {"orders": 0, "billed": 0, "collected": 0, "expenses": 0})["collected"] = r["v"]
        for r in expenses.values("expense_date").annotate(v=Sum("amount")):
            daily.setdefault(r["expense_date"], {"orders": 0, "billed": 0, "collected": 0, "expenses": 0})["expenses"] = r["v"]

        billed = _sum(orders, "total_due")
        collected = _sum(collections, "collected_amount")
        expense_total = _sum(expenses, "amount")
        payment_total = _sum(payments, "amount")
        receipt_total = _sum(receipts, "amount")
        return Response({
            "date_from": date_from, "date_to": date_to,
            "totals": {
                "orders": orders.count(), "billed": billed, "tax": _sum(orders, "tax_amount"),
                "collected": collected, "outstanding": _sum(orders, "balance"),
                "other_receipts": receipt_total, "expenses": expense_total, "payments": payment_total,
                "net_cash": collected + receipt_total - expense_total - payment_total,
                "deliveries": deliveries.filter(delivery_status="DELIVERED").count(),
            },
            "daily": [{"date": d.isoformat(), **v} for d, v in sorted(daily.items())],
            "by_status": list(orders.values("status").annotate(n=Count("order_id"), amount=Sum("total_due")).order_by("status")),
            "by_branch": list(orders.values("inst_id", "inst__inst_name").annotate(
                n=Count("order_id"), amount=Sum("total_due"), balance=Sum("balance")).order_by("-amount")),
            "by_tran_type": list(collections.values("tran_type").annotate(n=Count("collection_id"),
                                                                          amount=Sum("collected_amount")).order_by("-amount")),
            "top_items": list(lines.annotate(item_name=F("item__item_name")).values("item_name").annotate(qty=Sum("nos"), amount=Sum("cost")).order_by("-amount")[:10]),
            "top_services": list(lines.annotate(service_name=F("service_type__service_type_name")).values("service_name").annotate(qty=Sum("nos"), amount=Sum("cost")).order_by("-amount")[:10]),
            "expenses_by_head": list(expenses.values("expense_head__expense_desc").annotate(amount=Sum("amount")).order_by("-amount")),
            "top_customers": list(orders.values("customer_id", "customer__customer_name").annotate(
                n=Count("order_id"), amount=Sum("total_due"), balance=Sum("balance")).order_by("-amount")[:10]),
        })
