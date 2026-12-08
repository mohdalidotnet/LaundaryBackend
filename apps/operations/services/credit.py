"""Credit invoices (act_customer_invoices), customer collections against them, and house-driver commissions."""
import uuid
from decimal import Decimal

from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone

from apps.common.audit import write_audit
from apps.common.constants import CREDIT, PAYMENT_MODES, CustomerNature, InvoiceStatus, OrderStatus
from apps.common.exceptions import BusinessRuleError

from ..models import Collection, CustomerInvoice, DriverCommission, Order
from .pricing import money


def _status(inv, order):
    if order.status == OrderStatus.CANCELLED:
        return InvoiceStatus.CANCELLED
    if inv.balance <= 0:
        return InvoiceStatus.PAID
    return InvoiceStatus.PARTIAL if inv.paid_amount > 0 else InvoiceStatus.OPEN


def sync_invoice(order):
    """Keep the order's credit invoice (if any) in step with the order's total and payments."""
    inv = CustomerInvoice.objects.filter(order_id=order.pk, active=True).first()
    if inv is None:
        return None
    # paid = settled so far (money collected and any discount given)
    inv.invoice_amount, inv.paid_amount, inv.balance = order.total_due, order.total_due - order.balance, order.balance
    inv.status = _status(inv, order)
    inv.updated_at = timezone.now()
    inv.save(update_fields=["invoice_amount", "paid_amount", "balance", "status", "updated_at"])
    return inv


@transaction.atomic
def create_invoice(user, order, due_date=None, notes=None):
    """Put an order on the customer's account (a credit sale)."""
    existing = CustomerInvoice.objects.filter(order_id=order.pk).first()
    if existing:
        return existing
    if order.status == OrderStatus.CANCELLED:
        raise BusinessRuleError("A cancelled order cannot be put on credit.")
    if order.balance <= 0:
        raise BusinessRuleError("The order is fully paid: there is nothing to put on credit.")
    now = timezone.now()
    inv = CustomerInvoice(
        invoice_no=f"TMP-{uuid.uuid4().hex}", customer_id=order.customer_id, order=order,
        invoice_date=order.order_date, due_date=due_date, invoice_amount=order.total_due,
        paid_amount=order.total_due - order.balance, balance=order.balance, status=InvoiceStatus.OPEN, notes=notes, active=True,
        inst_id=order.inst_id, tenant_id=order.tenant_id, created_by=user.user_id, created_at=now)
    inv.status = _status(inv, order)
    inv.save()
    inv.invoice_no = f"CI{inv.invoice_id:05d}"
    inv.save(update_fields=["invoice_no"])
    write_audit(user, "CREATE", "customer_invoice", inv.invoice_id, inv.invoice_no, tenant_id=order.tenant_id,
                inst_id=order.inst_id)
    return inv


@transaction.atomic
def collect_from_customer(user, customer, amount, tran_type="CASH", tran_ref=None, invoice_ids=None,
                          idempotency_key=None, discount=0):
    """Customer Collection: take one payment (plus an optional discount) from a customer and settle their open
    credit invoices, oldest first (or only `invoice_ids`). Each invoice gets its own customer_collection receipt.
    The money settles the oldest invoices first; the discount covers what the money leaves of the next ones."""
    from .orders import collect_payment

    if tran_type not in PAYMENT_MODES:
        raise BusinessRuleError(f"Choose how the money was received ({', '.join(PAYMENT_MODES)}).")
    key = idempotency_key or str(uuid.uuid4())
    done = list(Collection.objects.filter(customer_id=customer.pk, idempotency_key__startswith=f"{key}-inv"))
    if done:
        return done
    amount, discount = money(amount), money(discount or 0)
    if amount < 0 or discount < 0:
        raise BusinessRuleError("Amount and discount cannot be negative.")
    if amount + discount <= 0:
        raise BusinessRuleError("Enter an amount or a discount.")
    invoices = CustomerInvoice.objects.select_for_update().filter(
        customer=customer, active=True, balance__gt=0, status__in=[InvoiceStatus.OPEN, InvoiceStatus.PARTIAL])
    if invoice_ids:
        invoices = invoices.filter(pk__in=invoice_ids)
    invoices = list(invoices.order_by("invoice_date", "invoice_id"))
    outstanding = sum((i.balance for i in invoices), Decimal(0))
    if not invoices:
        raise BusinessRuleError("This customer has no open credit invoices.")
    if amount + discount > outstanding:
        raise BusinessRuleError(f"Amount{' and discount' if discount else ''} exceed the outstanding credit "
                                f"({outstanding}).")
    cash_left, disc_left, collections = amount, discount, []
    for inv in invoices:
        if cash_left + disc_left <= 0:
            break
        part = min(cash_left + disc_left, inv.balance)
        cash = min(cash_left, part)
        disc = money(part - cash)
        collections.append(collect_payment(user, inv.order, cash, tran_type, tran_ref,
                                           idempotency_key=f"{key}-inv{inv.invoice_id}", discount=disc))
        cash_left, disc_left = money(cash_left - cash), money(disc_left - disc)
    return collections


# ------------------------------------------------------------------ house-driver commissions
def _pending_orders(customer):
    last = DriverCommission.objects.filter(customer=customer, active=True).aggregate(m=Max("upto_order_id"))["m"]
    qs = Order.objects.filter(customer=customer).exclude(status=OrderStatus.CANCELLED)
    if last:
        qs = qs.filter(order_id__gt=last)
    return qs.order_by("order_id"), last


def commission_summary(customer):
    qs, last = _pending_orders(customer)
    agg = qs.aggregate(amount=Sum("total_due"), upto=Max("order_id"))
    given = DriverCommission.objects.filter(customer=customer, active=True).aggregate(
        total=Sum("commission_amount"), orders=Sum("order_count"))
    return {"pending_orders": qs.count(), "pending_amount": agg["amount"] or 0, "last_upto_order_id": last,
            "pending_upto_order_id": agg["upto"], "commission_given": given["total"] or 0,
            "orders_commissioned": given["orders"] or 0}


@transaction.atomic
def give_commission(user, customer, *, commission_amount, commission_percent=None, upto_order_id=None,
                    tran_type="CASH", tran_ref=None, notes=None, commission_date=None):
    if customer.customer_nature != CustomerNature.HOUSE_DRIVER:
        raise BusinessRuleError("Commission is only given to house-driver customers.")
    if tran_type == CREDIT:
        raise BusinessRuleError("Choose how the commission was paid.")
    qs, _ = _pending_orders(customer)
    if upto_order_id:
        qs = qs.filter(order_id__lte=upto_order_id)
    orders = list(qs.values("order_id", "total_due"))
    if not orders:
        raise BusinessRuleError("No new orders since the last commission.")
    order_amount = money(sum((o["total_due"] for o in orders), Decimal(0)))
    commission_amount = money(commission_amount)
    if commission_amount <= 0:
        raise BusinessRuleError("Commission must be greater than zero.")
    now = timezone.now()
    first = Order.objects.only("inst_id").get(pk=orders[0]["order_id"])
    c = DriverCommission.objects.create(
        voucher_no=f"TMP-{uuid.uuid4().hex}", customer=customer, from_order_id=orders[0]["order_id"],
        upto_order_id=orders[-1]["order_id"], order_count=len(orders), order_amount=order_amount,
        commission_percent=commission_percent, commission_amount=commission_amount,
        commission_date=commission_date or timezone.localdate(), tran_type=tran_type, tran_ref=tran_ref,
        notes=notes, active=True, inst_id=user.branch_id or first.inst_id, tenant_id=customer.tenant_id,
        created_by=user.user_id, created_at=now)
    c.voucher_no = f"HC{c.commission_id:05d}"
    c.save(update_fields=["voucher_no"])
    write_audit(user, "PAY", "driver_commission", c.commission_id, f"{c.voucher_no} {commission_amount}",
                tenant_id=c.tenant_id, inst_id=c.inst_id)
    return c


@transaction.atomic
def void_commission(user, commission):
    if not commission.active:
        raise BusinessRuleError("Commission is already void.")
    latest = DriverCommission.objects.filter(customer_id=commission.customer_id, active=True) \
        .order_by("-upto_order_id").first()
    if latest and latest.pk != commission.pk:
        raise BusinessRuleError(f"Void the latest commission of this customer first ({latest.voucher_no}).")
    commission.active = False
    commission.save(update_fields=["active"])
    write_audit(user, "DELETE", "driver_commission", commission.commission_id, commission.voucher_no,
                tenant_id=commission.tenant_id, inst_id=commission.inst_id)


def customer_ledger(customer, date_from=None, date_to=None):
    """Customer ledger: every order (amount due) and every payment received (amount collected), oldest first,
    with a running balance. Cancelled orders and void payments are left out. With date_from, everything before
    it is summed into an opening balance."""
    tz = timezone.get_current_timezone()
    orders = Order.objects.filter(customer_id=customer.customer_id).exclude(status=OrderStatus.CANCELLED)
    cols = Collection.objects.filter(customer_id=customer.customer_id, active=True).select_related("order")
    entries = []
    for o in orders.values("order_id", "order_no", "order_date", "total_due"):
        entries.append({"date": o["order_date"], "kind": "ORDER", "order_id": o["order_id"], "order_no": o["order_no"],
                        "ref": None, "due_amount": money(o["total_due"]), "collected_amount": Decimal("0.00"),
                        "_sort": (o["order_date"], 0, o["order_id"])})
    for c in cols:
        d = timezone.localtime(c.collected_date, tz).date() if c.collected_date else None
        entries.append({"date": d, "kind": "PAYMENT", "order_id": c.order_id, "order_no": c.order.order_no if c.order_id else None,
                        "ref": f"{c.receipt_no} · {c.tran_type}{f' {c.tran_ref}' if c.tran_ref else ''}"
                               + (f" · discount {money(c.discount_amount)}" if c.discount_amount else ""),
                        # a discount settles the order like money received
                        "due_amount": Decimal("0.00"), "collected_amount": money(c.collected_amount + c.discount_amount),
                        "_sort": (d, 1, c.collection_id)})
    entries.sort(key=lambda e: e["_sort"])

    opening = Decimal("0.00")
    rows, balance = [], Decimal("0.00")
    for e in entries:
        e.pop("_sort")
        if date_from and e["date"] < date_from:
            opening += e["due_amount"] - e["collected_amount"]
            continue
        if date_to and e["date"] > date_to:
            continue
        if not rows:
            balance = opening
        balance += e["due_amount"] - e["collected_amount"]
        rows.append({**e, "sl_no": len(rows) + 1, "balance": money(balance)})
    total_due = sum((r["due_amount"] for r in rows), Decimal("0.00"))
    total_collected = sum((r["collected_amount"] for r in rows), Decimal("0.00"))
    return {"customer_id": customer.customer_id, "customer_name": customer.customer_name, "mobile": customer.mobile,
            "date_from": date_from, "date_to": date_to, "opening_balance": money(opening), "rows": rows,
            "total_due": money(total_due), "total_collected": money(total_collected),
            "closing_balance": money(opening + total_due - total_collected)}
