"""Order lifecycle: create/edit with pricing, status workflow, payments, delivery."""
import logging
import uuid
from datetime import datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.administration.models import NotificationLog, TenantSettings
from apps.common.audit import write_audit
from apps.common.constants import CREDIT, DeliveryStatus, OrderStatus, PaymentStatus
from apps.common.exceptions import BusinessRuleError

from ..models import (
    Collection, CustomerInvoice, Delivery, DeliveryStatusHistory, Item, ItemServicePrice, Order, OrderDetail, OrderStatusHistory,
    ServiceType,
)
from . import credit, numbering
from .pricing import money, payment_status, price_line

logger = logging.getLogger("apps.orders")
EDITABLE = {OrderStatus.COLLECTED_TAGGED, OrderStatus.RECEIVED, OrderStatus.WASHING}


def add_history(order, status, user, note=None):
    OrderStatusHistory.objects.create(order=order, status=status, changed_by=user.user_id,
                                      changed_at=timezone.now(), note=note)


def _build_lines(tenant_id, items):
    """Resolve and price order lines from {item_id, service_type_id, nos}."""
    if not items:
        raise BusinessRuleError("Add at least one item to the order.")
    item_ids = {i["item_id"] for i in items}
    service_ids = {i["service_type_id"] for i in items}
    if len(service_ids) > 1:
        raise BusinessRuleError("An order can have only one service type.")
    item_map = Item.objects.in_bulk(item_ids)
    service_map = ServiceType.objects.in_bulk(service_ids)
    prices = {(p.item_id, p.service_id): p.rate for p in
              ItemServicePrice.objects.filter(tenant_id=tenant_id, item_id__in=item_ids,
                                              service_id__in=service_ids, active=True)}
    lines = []
    for row in items:
        item, service = item_map.get(row["item_id"]), service_map.get(row["service_type_id"])
        if not item or item.tenant_id != tenant_id or not item.active:
            raise BusinessRuleError(f"Item {row['item_id']} is not available.")
        if not service or service.tenant_id != tenant_id or not service.active:
            raise BusinessRuleError(f"Service {row['service_type_id']} is not available.")
        rate = prices.get((item.item_id, service.service_type_id))
        if rate is None:
            raise BusinessRuleError(f"No price configured for {item.item_name} / {service.service_type_name}.")
        if not item.dynamic_sized and row["nos"] != int(row["nos"]):
            raise BusinessRuleError(f"Quantity of {item.item_name} must be a whole number.")
        if item.dynamic_price:
            # dynamic price: the rate typed on the sale (the price list rate is only the starting value)
            if row.get("rate") is not None:
                rate = row["rate"]
            if rate <= 0:
                raise BusinessRuleError(f"Enter the rate for {item.item_name} (dynamic price).")
        amounts = price_line(row["nos"], rate, service.extra_percent, service.reduction_percent, item.tax_percent)
        lines.append({"item": item, "service": service, "nos": row["nos"], "unit_price": rate, "amounts": amounts})
    return lines


def order_discount(order):
    """Discount given on the order's active payments (customer_collection.discount_amount)."""
    if not order.pk:
        return money(0)
    return money(Collection.objects.filter(order_id=order.pk, active=True).aggregate(
        v=Sum("discount_amount"))["v"] or 0)


def _settle(order, discount=None):
    """Balance and payment status from the total, the amount paid (advance) and the discount given."""
    discount = order_discount(order) if discount is None else discount
    order.balance = money(order.total_due - order.advance - discount)
    order.payment_status = payment_status(order.total_due, order.advance + discount)


def _apply_totals(order, lines):
    order.total_item = len(lines)
    order.item_total = money(sum(l["amounts"].line_base for l in lines))
    order.service_amount = money(sum(l["amounts"].service_adjustment for l in lines))
    order.tax_amount = money(sum(l["amounts"].tax_amount for l in lines))
    order.total_due = money(sum(l["amounts"].cost for l in lines))
    discount = order_discount(order)
    if order.advance + discount > order.total_due:
        raise BusinessRuleError("Order total cannot be less than the amount already paid (with discount).")
    _settle(order, discount)


def _write_lines(order, lines, user, status):
    now = timezone.now()
    OrderDetail.objects.bulk_create([
        OrderDetail(order=order, nos=l["nos"], item=l["item"], service_type=l["service"],
                    unit_price=l["unit_price"], tax_percent=l["item"].tax_percent,
                    extra_percent=l["service"].extra_percent, reduction_percent=l["service"].reduction_percent,
                    line_base=l["amounts"].line_base, service_adjustment=l["amounts"].service_adjustment,
                    tax_amount=l["amounts"].tax_amount, cost=l["amounts"].cost, status=status,
                    inst_id=order.inst_id, tenant_id=order.tenant_id, created_by=user.user_id, created_at=now)
        for l in lines
    ])


@transaction.atomic
def create_order(user, *, tenant_id, inst_id, customer, items, booking=None, order_date=None,
                 service_mode="WALK_IN", delivery_on=None, idempotency_key=None, payment=None):
    if idempotency_key:
        existing = Order.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            if existing.tenant_id != tenant_id:
                raise BusinessRuleError("Idempotency key already used.")
            return existing, False
    if customer.tenant_id != tenant_id or not customer.active:
        raise BusinessRuleError("Customer is not available.")
    if booking and (booking.customer_id != customer.customer_id or booking.tenant_id != tenant_id):
        raise BusinessRuleError("Booking does not belong to this customer.")

    lines = _build_lines(tenant_id, items)
    now = timezone.now()
    prefix = TenantSettings.objects.filter(pk=tenant_id).values_list("order_prefix", flat=True).first() or "ORD"
    order = Order(customer=customer, booking=booking, order_date=order_date or timezone.localdate(),
                  service_mode=service_mode, status=OrderStatus.COLLECTED_TAGGED, delivery_on=delivery_on,
                  idempotency_key=idempotency_key or str(uuid.uuid4()), inst_id=inst_id, tenant_id=tenant_id,
                  created_by=user.user_id, created_at=now, advance=money(0),
                  order_no=f"TMP-{uuid.uuid4().hex}", tag_code="TMP")
    _apply_totals(order, lines)
    try:
        with transaction.atomic():
            order.save()
    except IntegrityError:
        existing = Order.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing, False
        raise
    order.order_no = numbering.order_no(prefix, inst_id, order.order_id)
    order.tag_code = numbering.tag_code(order.order_id)
    order.save(update_fields=["order_no", "tag_code"])
    _write_lines(order, lines, user, OrderStatus.COLLECTED_TAGGED)
    add_history(order, OrderStatus.COLLECTED_TAGGED, user, "Order created")

    if payment and (money(payment.get("amount")) > 0 or money(payment.get("discount")) > 0):
        collect_payment(user, order, payment.get("amount") or 0, payment.get("tran_type", "CASH"),
                        payment.get("tran_ref"), idempotency_key=f"{order.idempotency_key}-advance",
                        discount=payment.get("discount") or 0)
        order.refresh_from_db()

    NotificationLog.objects.create(
        tenant_id=tenant_id, channel="LOG", event_name="ORDER_RECEIVED", recipient=customer.mobile,
        message=f"Order {order.order_no} received. Total {order.total_due}.", status="SKIPPED", created_at=now)
    write_audit(user, "CREATE", "order", order.order_id, order.order_no, tenant_id=tenant_id, inst_id=inst_id)
    return order, True


@transaction.atomic
def update_order_items(user, order, items, delivery_on=None):
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status not in EDITABLE:
        raise BusinessRuleError(f"Items cannot be changed once the order is {order.status}.")
    lines = _build_lines(order.tenant_id, items)
    _apply_totals(order, lines)
    if delivery_on is not None:
        order.delivery_on = delivery_on
    order.updated_by, order.updated_at = user.user_id, timezone.now()
    order.save()
    order.details.all().delete()
    _write_lines(order, lines, user, order.status)
    credit.sync_invoice(order)
    write_audit(user, "UPDATE", "order", order.order_id, order.total_due, tenant_id=order.tenant_id,
                inst_id=order.inst_id)
    return order


@transaction.atomic
def change_status(user, order, status, note=None):
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status in OrderStatus.CLOSED:
        raise BusinessRuleError(f"Order is already {order.status}.")
    if status == OrderStatus.CANCELLED:
        return cancel_order(user, order, note)
    if status == OrderStatus.DELIVERED:
        raise BusinessRuleError("Use the delivery screen to mark an order as delivered.")
    if status not in OrderStatus.FLOW:
        raise BusinessRuleError(f"Unknown status {status}.")
    if OrderStatus.position(status) <= OrderStatus.position(order.status):
        raise BusinessRuleError(f"Order cannot move back from {order.status} to {status}.")
    order.status = status
    order.updated_by, order.updated_at = user.user_id, timezone.now()
    order.save(update_fields=["status", "updated_by", "updated_at"])
    order.details.update(status=status)
    add_history(order, status, user, note)
    write_audit(user, "STATUS", "order", order.order_id, status, tenant_id=order.tenant_id, inst_id=order.inst_id)
    return order


@transaction.atomic
def cancel_order(user, order, reason):
    if not reason:
        raise BusinessRuleError("A cancellation reason is required.")
    if order.advance > 0 or order.collections.filter(active=True).exists():
        raise BusinessRuleError("Refund/void the collected payments before cancelling this order.")
    order.status = OrderStatus.CANCELLED
    order.cancelled_reason, order.cancelled_by = reason, user.user_id
    order.updated_by, order.updated_at = user.user_id, timezone.now()
    order.save()
    order.details.update(status=OrderStatus.CANCELLED)
    add_history(order, OrderStatus.CANCELLED, user, reason)
    credit.sync_invoice(order)
    write_audit(user, "STATUS", "order", order.order_id, OrderStatus.CANCELLED, tenant_id=order.tenant_id,
                inst_id=order.inst_id)
    return order


@transaction.atomic
def collect_payment(user, order, amount, tran_type="CASH", tran_ref=None, idempotency_key=None, discount=0):
    """Payment against an order: `amount` received plus an optional `discount`; both lower the balance."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    if idempotency_key:
        dup = Collection.objects.filter(order=order, idempotency_key=idempotency_key).first()
        if dup:
            return dup
    amount, discount = money(amount), money(discount or 0)
    if order.status == OrderStatus.CANCELLED:
        raise BusinessRuleError("Cannot collect payment for a cancelled order.")
    if amount < 0 or discount < 0:
        raise BusinessRuleError("Amount and discount cannot be negative.")
    if amount + discount <= 0:
        raise BusinessRuleError("Amount must be greater than zero.")
    if tran_type == CREDIT:
        raise BusinessRuleError("Credit is not a payment: choose how the money was received.")
    if amount + discount > order.balance:
        raise BusinessRuleError(f"Amount{' and discount' if discount else ''} exceed the outstanding balance "
                                f"({order.balance}).")
    now = timezone.now()
    collection = Collection.objects.create(
        order=order, customer_id=order.customer_id, collected_amount=amount, discount_amount=discount,
        receipt_no=f"TMP-{uuid.uuid4().hex}",
        tran_type=tran_type, tran_ref=tran_ref, idempotency_key=idempotency_key or str(uuid.uuid4()),
        collected_date=now, business_date=timezone.localdate(), active=True, created_by=user.user_id,
        created_at=now, inst_id=order.inst_id, tenant_id=order.tenant_id)
    collection.receipt_no = numbering.receipt_no(collection.collection_id)
    collection.save(update_fields=["receipt_no"])

    order.advance = money(order.advance + amount)
    _settle(order)
    order.updated_by, order.updated_at = user.user_id, now
    fields = ["advance", "balance", "payment_status", "updated_by", "updated_at"]
    if order.balance == 0 and order.status not in (OrderStatus.PAYMENTS_DONE, *OrderStatus.CLOSED):
        order.status = OrderStatus.PAYMENTS_DONE
        fields.append("status")
        add_history(order, OrderStatus.PAYMENTS_DONE, user, "Payment collected")
    order.save(update_fields=fields)
    credit.sync_invoice(order)
    write_audit(user, "COLLECT", "order", order.order_id, f"{amount}" + (f" + discount {discount}" if discount else ""),
                tenant_id=order.tenant_id, inst_id=order.inst_id)
    return collection


@transaction.atomic
def void_collection(user, collection):
    if not collection.active:
        raise BusinessRuleError("Collection is already void.")
    order = Order.objects.select_for_update().get(pk=collection.order_id)
    if order.status == OrderStatus.DELIVERED:
        raise BusinessRuleError("Cannot void a payment of a delivered order.")
    collection.active = False
    collection.save(update_fields=["active"])
    order.advance = money(order.advance - collection.collected_amount)
    _settle(order)
    order.updated_by, order.updated_at = user.user_id, timezone.now()
    order.save(update_fields=["advance", "balance", "payment_status", "updated_by", "updated_at"])
    credit.sync_invoice(order)
    write_audit(user, "DELETE", "collection", collection.collection_id, collection.receipt_no,
                tenant_id=order.tenant_id, inst_id=order.inst_id)


@transaction.atomic
def save_delivery(user, order, *, driver=None, vehicle=None, delivery_status=DeliveryStatus.DELIVERED,
                  received_by_name=None, notes=None, assigned_date=None, assigned_time=None):
    """assigned_date / assigned_time: when the order was given to the driver (defaults to now when a driver is set)."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status not in (OrderStatus.READY_TO_DELIVER, OrderStatus.PAYMENTS_DONE):
        raise BusinessRuleError("Only orders that are ready or paid can be delivered.")
    if delivery_status == DeliveryStatus.DELIVERED:
        ensure_collected(order)
    for ref in (driver, vehicle):
        if ref is not None and ref.tenant_id != order.tenant_id:
            raise BusinessRuleError("Driver/vehicle belongs to another tenant.")
    now = timezone.now()
    local = timezone.localtime(now)
    if driver is not None:
        assigned_date = assigned_date or local.date()
        assigned_time = (assigned_time or local.time()).replace(microsecond=0)
        if assigned_date < order.order_date:
            raise BusinessRuleError(
                f"Assigned date cannot be before the order date ({order.order_date.strftime('%d/%m/%Y')}).")
    else:
        assigned_date = assigned_time = None
    delivery = Delivery.objects.create(
        assigned_date=assigned_date, assigned_time=assigned_time,
        order=order, driver=driver, vehicle=vehicle, delivery_status=delivery_status, delivery_by=user.user_id,
        delivered_at=now if delivery_status == DeliveryStatus.DELIVERED else None, received_by_name=received_by_name,
        active=True, notes=notes, inst_id=order.inst_id, tenant_id=order.tenant_id, created_at=now)
    DeliveryStatusHistory.objects.create(delivery=delivery, status=delivery_status, changed_by=user.user_id,
                                         changed_at=now, note=notes)
    if delivery_status == DeliveryStatus.DELIVERED:
        _mark_delivered(user, order)
    write_audit(user, "CREATE", "delivery", delivery.delivery_id, order.order_no, tenant_id=order.tenant_id,
                inst_id=order.inst_id)
    return delivery


def ensure_collected(order):
    """An order is delivered only once its balance is collected: paid in full (Cash, Card, Farwan, Cheque, with
    any discount) or put on the customer's account with mode Credit (an active credit invoice)."""
    if order.balance <= 0:
        return
    if CustomerInvoice.objects.filter(order_id=order.pk, active=True).exists():
        return
    raise BusinessRuleError(
        f"Collect the balance of {order.balance} before delivering {order.order_no}: "
        "choose a mode (Cash, Card, Farwan, Cheque or Credit).")


def _mark_delivered(user, order):
    ensure_collected(order)
    order.status = OrderStatus.DELIVERED
    order.updated_by, order.updated_at = user.user_id, timezone.now()
    order.save(update_fields=["status", "updated_by", "updated_at"])
    order.details.update(status=OrderStatus.DELIVERED)
    add_history(order, OrderStatus.DELIVERED, user, "Delivery saved")


@transaction.atomic
def change_delivery_status(user, delivery, status, note=None, received_by_name=None, delivered_at=None):
    """delivered_at: when the order was handed over, as entered (an aware datetime carrying the user's own
    time-zone offset, so it is stored as the exact moment whatever the server's time zone)."""
    if delivery.delivery_status == DeliveryStatus.DELIVERED:
        raise BusinessRuleError("Delivery is already completed.")
    if status not in DeliveryStatus.ALL:
        raise BusinessRuleError("Unknown delivery status.")
    now = timezone.now()
    delivery.delivery_status = status
    if received_by_name:
        delivery.received_by_name = received_by_name
    if status == DeliveryStatus.DELIVERED:
        order = Order.objects.select_for_update().get(pk=delivery.order_id)
        when = delivered_at or now
        # the order date is a calendar date: allow for time-zone differences on that day (±14 h)
        start = timezone.make_aware(datetime.combine(order.order_date, time.min)) - timedelta(hours=14)
        if when < start:
            raise BusinessRuleError(
                f"Delivered date cannot be before the order date ({order.order_date.strftime('%d/%m/%Y')}).")
        delivery.delivered_at, delivery.delivery_by = when, user.user_id
        if order.status not in OrderStatus.CLOSED:
            _mark_delivered(user, order)
    delivery.save()
    DeliveryStatusHistory.objects.create(delivery=delivery, status=status, changed_by=user.user_id, changed_at=now,
                                         note=note)
    write_audit(user, "STATUS", "delivery", delivery.delivery_id, status, tenant_id=delivery.tenant_id,
                inst_id=delivery.inst_id)
    return delivery
