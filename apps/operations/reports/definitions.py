"""Report definitions. Each report turns validated parameters into ReportLab flowables.

Every report reads only existing tables and is scoped to one tenant (and optionally one branch).
"""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable

from django.db.models import Count, F, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.common.constants import BookingStatus, OrderStatus, PaymentStatus, TRAN_TYPES
from apps.customers.models import Booking

from apps.administration.models import ExpenseHead, PaymentHead, ReceiptHead
from apps.customers.models import Customer

from ..models import Collection, DailyExpense, DailyPayment, DailyReceipt, Order, Purchase, Supplier, SupplierPayment
from .pdf import Col, P, Spacer, Styles, amount, data_table, qty

ZERO = Decimal("0")


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


ACRONYMS = {"UPI", "ATM", "POS"}


def label(code: str | None) -> str:
    return " ".join(w if w in ACRONYMS else w.title() for w in (code or "").replace("_", " ").split())


def dmy(d) -> str:
    return d.strftime("%d/%m/%Y") if d else ""


@dataclass
class Params:
    tenant_id: int
    inst_id: int | None        # None = all branches of the tenant
    date_from: date | None
    date_to: date | None
    status: str | None = None
    tran_type: str | None = None
    payment_status: str | None = None
    supplier_id: int | None = None
    customer_id: int | None = None
    head_id: int | None = None

    def scope(self, qs, inst_field="inst_id"):
        qs = qs.filter(tenant_id=self.tenant_id)
        return qs.filter(**{inst_field: self.inst_id}) if self.inst_id else qs


@dataclass
class ReportDef:
    code: str
    title: str
    description: str
    build: Callable[[Params, Styles, float], list]
    uses_dates: bool = True
    landscape: bool = True
    status_options: list[str] | None = None
    extra: list[str] | None = None          # extra parameter names (tran_type, payment_status)
    # pick-lists the form shows: (parameter, lookup name, label, required)
    lookups: list[tuple[str, str, str, bool]] | None = None
    validate: Callable[[Params], None] | None = None

    def filters_text(self, p: Params) -> str:
        parts = []
        if p.status:
            parts.append(f"Status: {label(p.status)}")
        if p.payment_status:
            parts.append(f"Payment: {label(p.payment_status)}")
        if p.tran_type:
            parts.append(f"Mode: {label(p.tran_type)}")
        kind = ENTRY_KINDS.get(self.code)
        if kind and p.head_id:
            head = kind.head_model.objects.filter(pk=p.head_id).first()
            if head:
                parts.append(f"Head: {getattr(head, kind.head_code)} – {getattr(head, kind.head_desc)}")
        if self.code == "purchases" and p.supplier_id:
            supplier = Supplier.objects.filter(pk=p.supplier_id, tenant_id=p.tenant_id).first()
            if supplier:
                parts.append(f"Supplier: {supplier.supplier_name}")
        return "   ·   ".join(parts)


# --------------------------------------------------------------------------------------------- purchases
def purchase_report(p: Params, st: Styles, width: float) -> list:
    qs = p.scope(Purchase.objects.filter(active=True, purchase_date__range=(p.date_from, p.date_to)))
    if p.supplier_id:
        qs = qs.filter(supplier_id=p.supplier_id)
    qs = qs.select_related("supplier", "inst").prefetch_related("details__material", "details__unit") \
        .order_by("purchase_date", "purchase_id")
    all_branches = p.inst_id is None
    cols = [Col("Date", 18), Col("Purchase", 17), Col("Supplier", 36), Col("Supplier inv.", 22)]
    if all_branches:
        cols.append(Col("Branch", 24))
    cols += [Col("Materials", 62), Col("Total", 20, "r"), Col("Paid", 18, "r"), Col("Balance", 18, "r")]
    rows, tot = [], [ZERO, ZERO, ZERO]
    for pu in qs:
        materials = "\n".join(
            f"{d.material.material_name if d.material_id else '-'}: {qty(d.quantity)} {d.unit.unit_name if d.unit_id else ''}"
            f" x {amount(d.rate)} = {amount(d.price)}" for d in pu.details.all() if d.active)
        row = [dmy(pu.purchase_date), f"#{pu.purchase_id}", pu.supplier.supplier_name if pu.supplier_id else "-",
               pu.supplier_reference_no or "-"]
        if all_branches:
            row.append(pu.inst.inst_name if pu.inst_id else "-")
        row += [materials or "-", amount(pu.total_amount), amount(pu.paid_amount), amount(pu.balance)]
        rows.append(row)
        tot = [tot[0] + pu.total_amount, tot[1] + pu.paid_amount, tot[2] + pu.balance]
    if not rows:
        return []
    total = [f"Total ({plural(len(rows), 'purchase')})", "", "", ""] + ([""] if all_branches else []) + \
        ["", amount(tot[0]), amount(tot[1]), amount(tot[2])]
    return [data_table(st, cols, rows, total, width),
            Spacer(1, 4), P("Cancelled purchases are excluded.", st.note)]


# --------------------------------------------------------------------------------------------- collections
def collection_report(p: Params, st: Styles, width: float) -> list:
    qs = p.scope(Collection.objects.filter(active=True, business_date__range=(p.date_from, p.date_to)))
    if p.tran_type:
        qs = qs.filter(tran_type=p.tran_type)
    qs = qs.select_related("order", "customer", "inst").order_by("business_date", "collected_date", "collection_id")
    all_branches = p.inst_id is None
    cols = [Col("Date", 18), Col("Time", 11), Col("Receipt", 17), Col("Order", 20), Col("Customer", 44),
            Col("Mode", 15), Col("Reference", 26)]
    if all_branches:
        cols.append(Col("Branch", 24))
    cols += [Col("Discount", 18, "r"), Col("Amount", 22, "r")]
    rows, total, disc, by_mode = [], ZERO, ZERO, OrderedDict()
    for c in qs:
        row = [dmy(c.business_date), timezone.localtime(c.collected_date).strftime("%H:%M") if c.collected_date else "",
               c.receipt_no, c.order.order_no if c.order_id else "-",
               f"{c.customer.customer_name} ({c.customer.mobile})" if c.customer_id else "-",
               label(c.tran_type), c.tran_ref or "-"]
        if all_branches:
            row.append(c.inst.inst_name if c.inst_id else "-")
        row += [amount(c.discount_amount) if c.discount_amount else "", amount(c.collected_amount)]
        rows.append(row)
        total += c.collected_amount
        disc += c.discount_amount
        n, a = by_mode.get(c.tran_type, (0, ZERO))
        by_mode[c.tran_type] = (n + 1, a + c.collected_amount)
    if not rows:
        return []
    total_row = [f"Total ({plural(len(rows), 'receipt')})"] + [""] * (len(cols) - 3) + [amount(disc), amount(total)]
    mode_rows = [[label(m), str(n), amount(a)] for m, (n, a) in sorted(by_mode.items(), key=lambda x: -x[1][1])]
    return [
        data_table(st, cols, rows, total_row, width),
        P("Collections by payment mode", st.section),
        data_table(st, [Col("Mode", 40), Col("Receipts", 20, "r"), Col("Amount", 30, "r")], mode_rows,
                   ["Total", str(len(rows)), amount(total)], min(width, 110)),
        Spacer(1, 4), P("Amount = money received. Discount = given with the payment (not money received). "
                        "Voided receipts are excluded.", st.note),
    ]


# --------------------------------------------------------------------------------------------- orders
def order_report(p: Params, st: Styles, width: float) -> list:
    qs = p.scope(Order.objects.filter(order_date__range=(p.date_from, p.date_to)))
    if p.status:
        qs = qs.filter(status=p.status)
    if p.payment_status:
        qs = qs.filter(payment_status=p.payment_status)
    qs = qs.select_related("customer", "inst").order_by("order_date", "order_id")
    all_branches = p.inst_id is None
    cols = [Col("Date", 17), Col("Order no", 20), Col("Tag", 11), Col("Customer", 40), Col("Lines", 10, "r"),
            Col("Due on", 17)]
    if all_branches:
        cols.append(Col("Branch", 22))
    cols += [Col("Total", 18, "r"), Col("Paid", 17, "r"), Col("Balance", 17, "r"), Col("Payment", 16),
             Col("Status", 24)]
    rows, tot, by_status = [], [ZERO, ZERO, ZERO], OrderedDict()
    for o in qs:
        row = [dmy(o.order_date), o.order_no, o.tag_code,
               f"{o.customer.customer_name} ({o.customer.mobile})" if o.customer_id else "-",
               str(o.total_item), dmy(o.delivery_on) or "-"]
        if all_branches:
            row.append(o.inst.inst_name if o.inst_id else "-")
        row += [amount(o.total_due), amount(o.advance), amount(o.balance), label(o.payment_status), label(o.status)]
        rows.append(row)
        n, a = by_status.get(o.status, (0, ZERO))
        by_status[o.status] = (n + 1, a + o.total_due)
        if o.status != OrderStatus.CANCELLED:
            tot = [tot[0] + o.total_due, tot[1] + o.advance, tot[2] + o.balance]
    if not rows:
        return []
    lead = 7 if all_branches else 6
    total_row = [f"Total ({plural(len(rows), 'order')})"] + [""] * (lead - 1) + \
        [amount(tot[0]), amount(tot[1]), amount(tot[2]), "", ""]
    status_rows = [[label(s), str(n), amount(a)] for s, (n, a) in
                   sorted(by_status.items(), key=lambda x: OrderStatus.ALL.index(x[0]) if x[0] in OrderStatus.ALL else 99)]
    out = [data_table(st, cols, rows, total_row, width),
           P("Orders by status", st.section),
           data_table(st, [Col("Status", 40), Col("Orders", 20, "r"), Col("Amount", 30, "r")], status_rows,
                      None, min(width, 110))]
    if OrderStatus.CANCELLED in by_status:
        out += [Spacer(1, 4), P("Cancelled orders are listed but not included in the totals.", st.note)]
    return out


# --------------------------------------------------------------------------------------------- bookings
def booking_report(p: Params, st: Styles, width: float) -> list:
    qs = p.scope(Booking.objects.filter(active=True, booking_date__range=(p.date_from, p.date_to)))
    if p.status:
        qs = qs.filter(status=p.status)
    qs = qs.select_related("customer", "inst", "assigned_driver", "assigned_vehicle") \
        .order_by("booking_date", "booking_time", "booking_id")
    all_branches = p.inst_id is None
    cols = [Col("Date", 17), Col("Time", 11), Col("Booking", 14), Col("Customer", 40), Col("Pickup address", 60),
            Col("Driver / vehicle", 34)]
    if all_branches:
        cols.append(Col("Branch", 22))
    cols.append(Col("Status", 20))
    rows, by_status = [], defaultdict(int)
    for b in qs:
        driver = b.assigned_driver.driver_name if b.assigned_driver_id else ""
        vehicle = b.assigned_vehicle.vehicle_no if b.assigned_vehicle_id else ""
        row = [dmy(b.booking_date), b.booking_time.strftime("%H:%M") if b.booking_time else "", f"#{b.booking_id}",
               f"{b.customer.customer_name} ({b.customer.mobile})" if b.customer_id else "-",
               " · ".join(x for x in [b.pickup_address, b.landmark] if x) or "-",
               " · ".join(x for x in [driver, vehicle] if x) or "-"]
        if all_branches:
            row.append(b.inst.inst_name if b.inst_id else "-")
        row.append(label(b.status))
        rows.append(row)
        by_status[b.status] += 1
    if not rows:
        return []
    status_rows = [[label(s), str(by_status[s])] for s in BookingStatus.ALL if by_status.get(s)]
    return [data_table(st, cols, rows, [f"Total ({plural(len(rows), 'booking')})"] + [""] * (len(cols) - 1), width),
            P("Bookings by status", st.section),
            data_table(st, [Col("Status", 40), Col("Bookings", 20, "r")], status_rows, ["Total", str(len(rows))],
                       min(width, 80))]


# --------------------------------------------------------------------------------------------- daily summary
def _by_day(qs, date_field, value_field):
    return {r[date_field]: r["v"] for r in qs.values(date_field).annotate(v=Sum(value_field))}


def summary_report(p: Params, st: Styles, width: float) -> list:
    rng = (p.date_from, p.date_to)
    coll = _by_day(p.scope(Collection.objects.filter(active=True, business_date__range=rng)), "business_date",
                   "collected_amount")
    rec = _by_day(p.scope(DailyReceipt.objects.filter(active=True, receipt_date__range=rng)), "receipt_date", "amount")
    exp = _by_day(p.scope(DailyExpense.objects.filter(active=True, expense_date__range=rng)), "expense_date", "amount")
    pay = _by_day(p.scope(DailyPayment.objects.filter(active=True, payment_date__range=rng)), "payment_date", "amount")
    pur = _by_day(p.scope(Purchase.objects.filter(active=True, purchase_date__range=rng)), "purchase_date",
                  "total_amount")
    days = (p.date_to - p.date_from).days + 1
    if days <= 92:  # short ranges: every day, so gaps are visible
        dates = [p.date_from + timedelta(d) for d in range(days)]
    else:
        dates = sorted(set(coll) | set(rec) | set(exp) | set(pay) | set(pur))
    if not (coll or rec or exp or pay or pur):
        return []
    cols = [Col("Date", 22), Col("Day", 20), Col("Collections", 26, "r"), Col("Receipts", 24, "r"),
            Col("Expenses", 24, "r"), Col("Payments", 24, "r"), Col("Purchases", 24, "r"), Col("Net", 26, "r")]
    rows, tot = [], [ZERO] * 5
    for d in dates:
        v = [coll.get(d) or ZERO, rec.get(d) or ZERO, exp.get(d) or ZERO, pay.get(d) or ZERO, pur.get(d) or ZERO]
        rows.append([dmy(d), d.strftime("%A")] + [amount(x) for x in v] + [amount(v[0] + v[1] - v[2] - v[3] - v[4])])
        tot = [a + b for a, b in zip(tot, v)]
    total = ["Total", ""] + [amount(x) for x in tot] + [amount(tot[0] + tot[1] - tot[2] - tot[3] - tot[4])]
    note = ("Net = Collections + Receipts − Expenses − Payments − Purchases. "
            "Voided receipts and cancelled entries are excluded.")
    if days > 92:
        note += " Only days with activity are listed."
    out = [data_table(st, cols, rows, total, width), Spacer(1, 4), P(note, st.note)]
    if p.date_from == p.date_to:  # a single day: list the entries behind the totals
        for kind in ("receipts", "expenses", "payments"):
            part = ENTRY_KINDS[kind].build(p, st, width, compact=True)
            if part:
                out += [P(ENTRY_KINDS[kind].title, st.section)] + part
    return out


# --------------------------------------------------------------------------------------------- expense / payment / receipt entries
@dataclass
class EntryKind:
    title: str
    word: str
    model: type
    date_field: str
    head_model: type
    head_field: str
    head_code: str
    head_desc: str
    narration: str
    voucher_field: str     # "Voucher no" column
    receipt_field: str     # "Receipt no" column

    def head_label(self, e) -> str:
        h = getattr(e, self.head_field[:-3])
        return f"{getattr(h, self.head_code)} – {getattr(h, self.head_desc)}" if h else "-"

    def build(self, p: Params, st: Styles, width: float, compact: bool = False) -> list:
        """Entries listed by date; for a period also day-wise and head-wise totals."""
        qs = p.scope(self.model.objects.filter(active=True, **{f"{self.date_field}__range": (p.date_from, p.date_to)}))
        if p.head_id:
            qs = qs.filter(**{self.head_field: p.head_id})
        if p.tran_type:
            qs = qs.filter(tran_type=p.tran_type)
        qs = qs.select_related(self.head_field[:-3], "inst").order_by(self.date_field, "pk")
        all_branches = p.inst_id is None
        cols = [Col("Date", 22), Col("Voucher no", 24), Col("Receipt no", 24), Col("Head", 42),
                Col("Narration", 48), Col("Mode", 15), Col("Reference", 22)]
        if all_branches:
            cols.append(Col("Branch", 22))
        cols.append(Col("Amount", 22, "r"))
        rows, total, by_day, by_head = [], ZERO, OrderedDict(), OrderedDict()
        for e in qs:
            d = getattr(e, self.date_field)
            row = [dmy(d), getattr(e, self.voucher_field) or "-", getattr(e, self.receipt_field) or "-",
                   self.head_label(e), getattr(e, self.narration) or "-", label(e.tran_type), e.tran_reference or "-"]
            if all_branches:
                row.append(e.inst.inst_name if e.inst_id else "-")
            row.append(amount(e.amount))
            rows.append(row)
            total += e.amount
            n, a = by_day.get(d, (0, ZERO))
            by_day[d] = (n + 1, a + e.amount)
            h = self.head_label(e)
            n, a = by_head.get(h, (0, ZERO))
            by_head[h] = (n + 1, a + e.amount)
        if not rows:
            return []
        if compact:  # inside the single-day summary: every row has the same date
            cols, rows = cols[1:], [r[1:] for r in rows]
        out = [data_table(st, cols, rows, [f"Total ({plural(len(rows), self.word)})"] + [""] * (len(cols) - 2)
                          + [amount(total)], width)]
        if compact:
            return out
        if len(by_day) > 1:
            out += [P("Day-wise totals", st.section),
                    data_table(st, [Col("Date", 30), Col("Day", 26), Col("Entries", 20, "r"), Col("Amount", 30, "r")],
                               [[dmy(d), d.strftime("%A"), str(n), amount(a)] for d, (n, a) in by_day.items()],
                               ["Total", "", str(len(rows)), amount(total)], min(width, 130))]
        out += [P("Head-wise totals", st.section),
                data_table(st, [Col("Head", 60), Col("Entries", 20, "r"), Col("Amount", 30, "r")],
                           [[h, str(n), amount(a)] for h, (n, a) in sorted(by_head.items(), key=lambda x: -x[1][1])],
                           ["Total", str(len(rows)), amount(total)], min(width, 130)),
                Spacer(1, 4), P("Cancelled entries are excluded.", st.note)]
        return out


ENTRY_KINDS = {
    "expenses": EntryKind("Expense entries", "expense", DailyExpense, "expense_date", ExpenseHead, "expense_head_id",
                          "expense_code", "expense_desc", "expense_narration", "voucher_no", "receipt_no"),
    "payments": EntryKind("Payment entries", "payment", DailyPayment, "payment_date", PaymentHead, "payment_head_id",
                          "payment_code", "payment_desc", "payment_narration", "voucher_no", "receipt_no"),
    "receipts": EntryKind("Receipt entries", "receipt", DailyReceipt, "receipt_date", ReceiptHead, "receipt_head_id",
                          "receipt_code", "receipt_desc", "receipt_narration", "voucher_no", "receipt_no"),
}


# --------------------------------------------------------------------------------------------- ledgers
def _ledger(st: Styles, width: float, opening: Decimal, entries: list, debit_label: str, credit_label: str,
            balance_note: str) -> list:
    """entries: (date, sort key, type, number, details, debit, credit). Balance = opening + debit − credit."""
    entries.sort(key=lambda e: (e[0], e[1]))
    cols = [Col("Date", 18), Col("Type", 22), Col("No", 26), Col("Details", 70), Col(debit_label, 24, "r"),
            Col(credit_label, 24, "r"), Col("Balance", 26, "r")]
    rows = [["", "Opening balance", "", "", "", "", amount(opening)]]
    bal, dr, cr = opening, ZERO, ZERO
    for d, _, kind, no, details, debit, credit in entries:
        bal += debit - credit
        dr, cr = dr + debit, cr + credit
        rows.append([dmy(d), kind, no or "-", details or "-", amount(debit) if debit else "",
                     amount(credit) if credit else "", amount(bal)])
    total = [f"Closing balance ({len(entries)} {'entry' if len(entries) == 1 else 'entries'})", "", "", "",
             amount(dr), amount(cr), amount(bal)]
    return [data_table(st, cols, rows, total, width), Spacer(1, 4), P(balance_note, st.note)]


def _require(field, message):
    def check(p: Params):
        if not getattr(p, field):
            raise ValidationError({field: message})
    return check


def supplier_ledger(p: Params, st: Styles, width: float) -> list:
    supplier = Supplier.objects.filter(pk=p.supplier_id, tenant_id=p.tenant_id).first()
    if supplier is None:
        return []
    purchases = p.scope(Purchase.objects.filter(active=True, supplier_id=supplier.supplier_id))
    payments = p.scope(SupplierPayment.objects.filter(active=True, supplier_id=supplier.supplier_id))
    opening = (purchases.filter(purchase_date__lt=p.date_from).aggregate(v=Sum("total_amount"))["v"] or ZERO) - \
        (payments.filter(payment_date__lt=p.date_from).aggregate(v=Sum("amount"))["v"] or ZERO)
    # Date · Purchase # · Supplier invoice # · Due amount · Paid amount · Balance (owed to the supplier)
    entries = []
    for pu in purchases.filter(purchase_date__range=(p.date_from, p.date_to)):
        entries.append((pu.purchase_date, (0, pu.purchase_id), f"#{pu.purchase_id}", pu.supplier_reference_no,
                        pu.total_amount, ZERO))
    for pay in payments.filter(payment_date__range=(p.date_from, p.date_to)).select_related("purchase"):
        entries.append((pay.payment_date, (1, pay.payment_id),
                        f"#{pay.purchase_id}" if pay.purchase_id else "On account",
                        pay.purchase.supplier_reference_no if pay.purchase_id and pay.purchase else None,
                        ZERO, pay.amount))
    entries.sort(key=lambda e: (e[0], e[1]))
    cols = [Col("Date", 22), Col("Purchase #", 28), Col("Supplier invoice #", 50), Col("Due amount", 34, "r"),
            Col("Paid amount", 34, "r"), Col("Balance", 36, "r")]
    rows = [["", "Opening balance", "", "", "", amount(opening)]]
    bal, due, paid = opening, ZERO, ZERO
    for d, _, purchase_no, invoice_no, debit, credit in entries:
        bal += debit - credit
        due, paid = due + debit, paid + credit
        rows.append([dmy(d), purchase_no, invoice_no or "-", amount(debit) if debit else "",
                     amount(credit) if credit else "", amount(bal)])
    total = [f"Closing ({len(entries)} {'entry' if len(entries) == 1 else 'entries'})", "", "",
             amount(due), amount(paid), amount(bal)]
    head = P(f"{supplier.supplier_name}" + (f" · {supplier.mobile}" if supplier.mobile else "")
             + (f" · Tax No: {supplier.tax_no}" if supplier.tax_no else ""), st.section)
    return [head, data_table(st, cols, rows, total, width), Spacer(1, 4),
            P("Due amount = purchases, Paid amount = payments to the supplier, Balance = amount owed "
              "(due − paid). Cancelled purchases and payments are excluded.", st.note)]


def customer_ledger(p: Params, st: Styles, width: float) -> list:
    customer = Customer.objects.filter(pk=p.customer_id, tenant_id=p.tenant_id).first()
    if customer is None:
        return []
    orders = p.scope(Order.objects.filter(customer_id=customer.customer_id).exclude(status=OrderStatus.CANCELLED))
    colls = p.scope(Collection.objects.filter(active=True, customer_id=customer.customer_id))
    opening = (orders.filter(order_date__lt=p.date_from).aggregate(v=Sum("total_due"))["v"] or ZERO) - \
        (colls.filter(business_date__lt=p.date_from).aggregate(v=Sum(F("collected_amount") + F("discount_amount")))["v"]
         or ZERO)
    entries = []
    for o in orders.filter(order_date__range=(p.date_from, p.date_to)):
        entries.append((o.order_date, (0, o.order_id), "Order", o.order_no,
                        f"{plural(o.total_item, 'item')} · {label(o.status)}", o.total_due, ZERO))
    for c in colls.filter(business_date__range=(p.date_from, p.date_to)).select_related("order"):
        details = " · ".join(x for x in [label(c.tran_type), c.tran_ref,
                                         f"order {c.order.order_no}" if c.order_id else "",
                                         f"discount {amount(c.discount_amount)}" if c.discount_amount else ""] if x)
        entries.append((c.business_date, (1, c.collection_id), "Collection", c.receipt_no, details, ZERO,
                        c.collected_amount + c.discount_amount))
    head = P(f"{customer.customer_name}" + (f" · {customer.mobile}" if customer.mobile else ""), st.section)
    return [head] + _ledger(st, width, opening, entries, "Billed", "Collected",
                            "Balance = amount due from the customer (orders − collections and discounts). Cancelled orders "
                            "and voided receipts are excluded.")


# --------------------------------------------------------------------------------------------- current order status
def status_report(p: Params, st: Styles, width: float) -> list:
    qs = p.scope(Order.objects.exclude(status__in=OrderStatus.CLOSED))
    if p.status:
        qs = qs.filter(status=p.status)
    qs = qs.select_related("customer", "inst").order_by("order_date", "order_id")
    today = timezone.localdate()
    groups: dict[str, list] = OrderedDict((s, []) for s in OrderStatus.ALL if s not in OrderStatus.CLOSED)
    for o in qs:
        groups.setdefault(o.status, []).append(o)
    groups = OrderedDict((s, os_) for s, os_ in groups.items() if os_)
    if not groups:
        return []
    all_branches = p.inst_id is None
    summary_rows, n_all, t_all, b_all = [], 0, ZERO, ZERO
    for s, os_ in groups.items():
        t, b = sum((o.total_due for o in os_), ZERO), sum((o.balance for o in os_), ZERO)
        overdue = sum(1 for o in os_ if o.delivery_on and o.delivery_on < today)
        summary_rows.append([label(s), str(len(os_)), str(overdue), amount(t), amount(b)])
        n_all, t_all, b_all = n_all + len(os_), t_all + t, b_all + b
    out = [P("Summary", st.section),
           data_table(st, [Col("Status", 40), Col("Orders", 18, "r"), Col("Overdue", 18, "r"), Col("Amount", 28, "r"),
                           Col("Balance", 28, "r")], summary_rows,
                      ["Total", str(n_all), "", amount(t_all), amount(b_all)], min(width, 150))]
    cols = [Col("Order no", 20), Col("Tag", 11), Col("Order date", 18), Col("Age (days)", 13, "r"), Col("Customer", 46),
            Col("Due on", 24)]
    if all_branches:
        cols.append(Col("Branch", 24))
    cols += [Col("Total", 19, "r"), Col("Balance", 19, "r"), Col("Payment", 17)]
    for s, os_ in groups.items():
        rows = []
        for o in os_:
            due = dmy(o.delivery_on) if o.delivery_on else "-"
            if o.delivery_on and o.delivery_on < today:
                due += " (overdue)"
            row = [o.order_no, o.tag_code, dmy(o.order_date), str((today - o.order_date).days),
                   f"{o.customer.customer_name} ({o.customer.mobile})" if o.customer_id else "-", due]
            if all_branches:
                row.append(o.inst.inst_name if o.inst_id else "-")
            row += [amount(o.total_due), amount(o.balance), label(o.payment_status)]
            rows.append(row)
        lead = 7 if all_branches else 6
        total = [plural(len(os_), "order")] + [""] * (lead - 1) + [amount(sum((o.total_due for o in os_), ZERO)),
                                                            amount(sum((o.balance for o in os_), ZERO)), ""]
        out += [P(label(s), st.section), data_table(st, cols, rows, total, width)]
    return out


OPEN_STATUSES = [s for s in OrderStatus.ALL if s not in OrderStatus.CLOSED]

REPORTS: dict[str, ReportDef] = OrderedDict((r.code, r) for r in [
    ReportDef("summary", "Daily Summary Report", "Collections, receipts, expenses, payments and purchases day by day, with the net; a single day also lists the entries.",
              summary_report, landscape=False),
    ReportDef("collections", "Collection Report", "Payments received against orders, by receipt and payment mode.",
              collection_report, extra=["tran_type"]),
    ReportDef("purchases", "Purchase Report", "Material purchases with supplier, items, paid and balance.",
              purchase_report, lookups=[("supplier_id", "suppliers", "Supplier", False)]),
    ReportDef("orders", "Order Report", "Orders booked in the period with totals, payments and status.",
              order_report, status_options=OrderStatus.ALL, extra=["payment_status"]),
    ReportDef("bookings", "Pickup Booking Report", "Pickup bookings with address, driver and status.",
              booking_report, status_options=BookingStatus.ALL),
    ReportDef("order-status", "Current Order Status Report", "Every open order grouped by its current status, with age and overdue flags.",
              status_report, uses_dates=False, status_options=OPEN_STATUSES),
    ReportDef("expenses", "Expense Report", "Expense entries with voucher and receipt numbers; day-wise and head-wise totals.",
              ENTRY_KINDS["expenses"].build, extra=["tran_type"],
              lookups=[("head_id", "expense-heads", "Expense head", False)]),
    ReportDef("payments", "Payment Report", "Payment entries with voucher and receipt numbers; day-wise and head-wise totals.",
              ENTRY_KINDS["payments"].build, extra=["tran_type"],
              lookups=[("head_id", "payment-heads", "Payment head", False)]),
    ReportDef("receipts", "Receipt Report", "Receipt entries with voucher and receipt numbers; day-wise and head-wise totals.",
              ENTRY_KINDS["receipts"].build, extra=["tran_type"],
              lookups=[("head_id", "receipt-heads", "Receipt head", False)]),
    ReportDef("supplier-ledger", "Supplier Ledger", "Purchases and payments of one supplier with opening and running balance.",
              supplier_ledger, lookups=[("supplier_id", "suppliers", "Supplier", True)],
              validate=_require("supplier_id", "Choose a supplier.")),
    ReportDef("customer-ledger", "Customer Ledger", "Orders and collections of one customer with opening and running balance.",
              customer_ledger, lookups=[("customer_id", "customers", "Customer", True)],
              validate=_require("customer_id", "Choose a customer.")),
])

CHOICES = {
    "tran_type": TRAN_TYPES,
    "payment_status": [PaymentStatus.UNPAID, PaymentStatus.PARTIAL, PaymentStatus.PAID],
}
