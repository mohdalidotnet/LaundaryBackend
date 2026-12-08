""""Send on WhatsApp" for the order receipt and the invoice receipt.

No WhatsApp API is used: the server writes the receipt as a text message and returns a wa.me link to the customer's
WhatsApp number. The counter opens the link, WhatsApp (app or web) opens the chat with the text filled in, and the
staff press Send from the shop's own WhatsApp.
"""
from __future__ import annotations

import re
from decimal import Decimal
from urllib.parse import quote

from django.conf import settings
from django.utils import timezone

from apps.administration.models import Tenant, TenantSettings

from .pdf import amount, qty
from .receipt import previous_unpaid


def whatsapp_number(raw: str | None) -> str | None:
    """Digits for wa.me (international, no + or 00). Local numbers get WHATSAPP_COUNTRY_CODE in front."""
    digits = re.sub(r"\D", "", raw or "")
    if (raw or "").strip().startswith("+"):
        pass  # already international
    elif digits.startswith("00"):
        digits = digits[2:]
    else:
        code = re.sub(r"\D", "", getattr(settings, "WHATSAPP_COUNTRY_CODE", "") or "")
        local = digits.lstrip("0")
        if code and not digits.startswith(code) and len(local) <= 9:
            digits = code + local
    return digits if len(digits) >= 8 else None


def customer_number(customer):
    """The customer's WhatsApp number; the mobile when no WhatsApp number is saved. Returns (digits, source)."""
    wa = whatsapp_number(getattr(customer, "whatsapp_no", None))
    if wa:
        return wa, "whatsapp_no"
    mob = whatsapp_number(getattr(customer, "mobile", None))
    return (mob, "mobile") if mob else (None, None)


def _currency(tenant_id) -> str:
    s = TenantSettings.objects.filter(tenant_id=tenant_id).first()
    return (s.currency if s and s.currency else "QAR")


def _shop(order):
    tenant = Tenant.objects.filter(pk=order.tenant_id).first()
    name = (tenant.legal_name or tenant.tenant_name) if tenant else "Laundry"
    branch = order.inst
    phones = " / ".join(p for p in (getattr(branch, "phone1", None), getattr(branch, "mobile", None)) if p) if branch else ""
    lines = [f"*{name}*"]
    if branch and branch.inst_name and branch.inst_name.strip().lower() != name.strip().lower():
        lines.append(branch.inst_name)
    if phones:
        lines.append(f"Tel: {phones}")
    return lines


def _items(order, cur):
    lines, pieces = [], Decimal(0)
    details = list(order.details.all())
    for d in details:
        name = d.item.item_name if d.item else "Item"
        local = (d.item.local_name or "").strip() if d.item else ""
        if local and local != name:
            name = f"{name} / {local}"
        pieces += d.nos or 0
        lines.append(f"• {name}\n   {qty(d.nos)} × {amount(d.unit_price)} = {amount(d.line_base + d.service_adjustment)}")
    lines.append(f"Lines / pieces: {len(details)} / {qty(pieces)}")
    return lines


def _services(order):
    return ", ".join(sorted({d.service_type.service_type_name for d in order.details.all() if d.service_type}))


def _previous(order, current_balance, cur):
    prev = previous_unpaid(order)
    if not prev:
        return []
    total = sum((o.balance for o in prev), Decimal(0))
    out = ["", "*Previous unpaid orders*"]
    out += [f"{o.order_no} ({o.order_date.strftime('%d/%m/%Y')}): {amount(o.balance)}" for o in prev[:8]]
    if len(prev) > 8:
        out.append(f"{len(prev) - 8} more orders: {amount(sum((o.balance for o in prev[8:]), Decimal(0)))}")
    out += [f"Previous balance: {amount(total)}",
            f"*TOTAL OUTSTANDING: {cur} {amount(max(current_balance, Decimal(0)) + total)}*"]
    return out


def order_message(order) -> str:
    cur = _currency(order.tenant_id)
    created = timezone.localtime(order.created_at) if order.created_at else None
    out = _shop(order) + ["", "*ORDER RECEIPT*",
                          f"Order No: {order.order_no}"]
    if order.tag_code:
        out.append(f"Tag: {order.tag_code}")
    out.append(f"Date: {created.strftime('%d/%m/%Y %H:%M') if created else order.order_date.strftime('%d/%m/%Y')}")
    out.append(f"Customer: {order.customer.customer_name}")
    if _services(order):
        out.append(f"Service: {_services(order)}")
    if order.delivery_on:
        out.append(f"Delivery on: {order.delivery_on.strftime('%d/%m/%Y')}")
    out += ["", "*Items (Item / Qty × Rate = Amount)*"] + _items(order, cur) + [""]
    out.append(f"Sub total: {amount(order.item_total)}")
    if order.service_amount:
        out.append(f"Service adj.: {amount(order.service_amount)}")
    if order.tax_amount:
        out.append(f"Tax: {amount(order.tax_amount)}")
    out.append(f"*TOTAL: {cur} {amount(order.total_due)}*")
    discount = sum((c.discount_amount for c in order.collections.all() if c.active), Decimal(0))
    if discount > 0:
        out.append(f"Discount: {amount(discount)}")
    if order.advance and order.advance > 0:
        out.append(f"Advance paid: {amount(order.advance)}")
    out.append(f"*{'BALANCE DUE' if order.balance > 0 else 'BALANCE'}: {cur} {amount(order.balance)}*")
    if order.status == "CANCELLED":
        out.append("*** CANCELLED ***")
    else:
        out += _previous(order, order.balance, cur)
    out += ["", "Thank you for your co-operation!", "Please bring this receipt when collecting your clothes."]
    return "\n".join(out)


def payment_message(collection) -> str:
    order = collection.order
    cur = _currency(order.tenant_id)
    paid_at = timezone.localtime(collection.collected_date) if collection.collected_date else None
    active = [c for c in order.collections.all() if c.active]
    earlier = [c for c in active if c.collection_id < collection.collection_id]
    before = sum((c.collected_amount for c in earlier), Decimal(0))
    disc_before = sum((c.discount_amount for c in earlier), Decimal(0))
    paid_to_date = before + (collection.collected_amount if collection.active else 0)
    disc_to_date = disc_before + (collection.discount_amount if collection.active else 0)
    balance = order.total_due - paid_to_date - disc_to_date

    out = _shop(order) + ["", "*INVOICE RECEIPT*", f"Receipt No: {collection.receipt_no}",
                          f"Date: {paid_at.strftime('%d/%m/%Y %H:%M') if paid_at else collection.business_date.strftime('%d/%m/%Y')}",
                          f"Order No: {order.order_no}"]
    if order.tag_code:
        out.append(f"Tag: {order.tag_code}")
    out.append(f"Customer: {order.customer.customer_name}")
    out.append(f"Payment mode: {collection.tran_type}")
    if collection.tran_ref:
        out.append(f"Reference: {collection.tran_ref}")
    out += ["", "*Order details*"]
    if _services(order):
        out.append(f"Service: {_services(order)}")
    out += _items(order, cur) + ["", f"*AMOUNT RECEIVED: {cur} {amount(collection.collected_amount)}*"]
    if collection.discount_amount:
        out.append(f"*DISCOUNT: {cur} {amount(collection.discount_amount)}*")
    out.append(f"Order total: {amount(order.total_due)}")
    if before > 0:
        out.append(f"Paid earlier: {amount(before)}")
    if disc_before > 0:
        out.append(f"Discount earlier: {amount(disc_before)}")
    if disc_to_date > 0 and disc_to_date != collection.discount_amount:
        out.append(f"Discount to date: {amount(disc_to_date)}")
    out += [f"Paid to date: {amount(paid_to_date)}",
            f"*{'BALANCE DUE' if balance > 0 else 'BALANCE'}: {cur} {amount(balance)}*",
            "Fully paid" if balance <= 0 else "Partly paid"]
    if not collection.active:
        out.append("*** VOID ***")
    elif order.status != "CANCELLED":
        out += _previous(order, balance, cur)
    out += ["", "Thank you for your co-operation!", "Please keep this receipt as proof of payment."]
    return "\n".join(out)


def share(customer, text: str) -> dict:
    """Response of the whatsapp actions: number, text and the wa.me link (None when the customer has no number)."""
    phone, source = customer_number(customer)
    return {"phone": phone, "number_source": source, "customer_name": customer.customer_name, "text": text,
            "url": f"https://wa.me/{phone}?text={quote(text)}" if phone else None}
