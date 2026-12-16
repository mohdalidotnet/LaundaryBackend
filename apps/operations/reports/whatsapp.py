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
from .receipt import previous_unpaid, receipt_title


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


# ------------------------------------------------------------------ layout
# The receipt body is sent inside a WhatsApp monospace block (``` … ```) so its columns stay aligned like the printed
# receipt. W = 32 characters fits a phone screen without wrapping.
W = 32
LABEL_W = 9  # "Order No " … "Customer "
FENCE = "```"


def _line(ch="-"):
    return ch * W


def _center(text):
    return text.center(W).rstrip()


def _wrap(text, width):
    """Split text into pieces of at most `width` characters, on spaces where possible."""
    words, lines, cur = str(text).split(), [], ""
    for w in words:
        while len(w) > width:  # a single very long word
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(w[:width])
            w = w[width:]
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= width:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


def _field(label, value):
    """'Label    : value', the value wrapped under itself."""
    if value in (None, ""):
        return []
    pieces = _wrap(value, W - LABEL_W - 2)
    out = [f"{label:<{LABEL_W}}: {pieces[0]}"]
    out += [" " * (LABEL_W + 2) + p for p in pieces[1:]]
    return out


def _money_row(label, value):
    """Label on the left, amount on the right edge."""
    value = str(value)
    room = W - len(value) - 1
    if len(label) > room:
        return _wrap(label, W) + [value.rjust(W)]
    return [f"{label:<{room}} {value}"]


# item table columns: Item | Qty | Rate | Amount  (14 + 4 + 6 + 8 = 32)
COLS = (14, 4, 6, 8)


def _item_rows(name, nos, rate, total):
    iw, qw, rw, aw = COLS
    q, r, a = qty(nos), amount(rate), amount(total)
    if len(q) >= qw or len(r) >= rw or len(a) >= aw:  # figures too wide for the columns: their own line
        return _wrap(name, W) + [p.rjust(W) for p in _wrap(f"{q} x {r} = {a}", W)]
    nums = f"{q:>{qw}}{r:>{rw}}{a:>{aw}}"
    pieces = _wrap(name, iw - 1)
    out = [f"{pieces[0]:<{iw}}{nums}"]
    out += [p for p in pieces[1:]]
    return out


def _items(order):
    iw, qw, rw, aw = COLS
    out = [f"{'Item':<{iw}}{'Qty':>{qw}}{'Rate':>{rw}}{'Amount':>{aw}}", _line()]
    pieces = Decimal(0)
    details = list(order.details.all())
    for d in details:
        name = d.item.item_name if d.item else "Item"
        out += _item_rows(name, d.nos, d.unit_price, d.line_base + d.service_adjustment)
        local = (d.item.local_name or "").strip() if d.item else ""
        if local and local != name:
            out.append(f"  {local}")
        pieces += d.nos or 0
    out += [_line(), *_money_row("Lines / pieces", f"{len(details)} / {qty(pieces)}")]
    return out


def _services(order):
    return ", ".join(sorted({d.service_type.service_type_name for d in order.details.all() if d.service_type}))


def _previous(order, cur):
    prev = previous_unpaid(order)
    if not prev:
        return []
    total = sum((o.balance for o in prev), Decimal(0))
    return [_line(), *_money_row(f"Previous balance ({cur})", amount(total))]


def _location(order):
    from .receipt import location_url

    url = location_url(order.inst)
    return ["", f"📍 Our location: {url}"] if url else []


def _message(order, title, body, note):
    """Shop header (bold), the receipt body in a monospace block, then the thank-you note and the location link."""
    head = _shop(order)
    block = [_line("="), _center(title), _line("="), *body]
    return "\n".join([*head, "", FENCE + "\n" + "\n".join(block) + "\n" + FENCE, "",
                      "*Thank you for your co-operation!*", note, *_location(order)])


def order_message(order) -> str:
    cur = _currency(order.tenant_id)
    created = timezone.localtime(order.created_at) if order.created_at else None
    body = [
        *_field("Order No", order.order_no),
        *_field("Tag", order.tag_code),
        *_field("Date", created.strftime("%d/%m/%Y %H:%M") if created else order.order_date.strftime("%d/%m/%Y")),
        *_field("Customer", order.customer.customer_name),
        *_field("Mobile", order.customer.mobile),
        *_field("Service", _services(order)),
        *_field("Delivery", order.delivery_on.strftime("%d/%m/%Y") if order.delivery_on else None),
        _line(),
        *_items(order),
        _line(),
        *_money_row("Sub total", amount(order.item_total)),
    ]
    if order.service_amount:
        body += _money_row("Service adj.", amount(order.service_amount))
    if order.tax_amount:
        body += _money_row("Tax", amount(order.tax_amount))
    body += [_line("="), *_money_row(f"TOTAL ({cur})", amount(order.total_due)), _line("=")]
    active = [c for c in order.collections.all() if c.active]
    discount = sum((c.discount_amount for c in active), Decimal(0))
    if discount > 0:
        body += _money_row("Discount", amount(discount))
    if order.advance and order.advance > 0:
        modes = sorted({c.tran_type for c in active if c.collected_amount > 0})
        body += _money_row("Advance paid" + (f" ({', '.join(modes)})" if modes else ""), amount(order.advance))
    body += _money_row(f"{'BALANCE DUE' if order.balance > 0 else 'BALANCE'} ({cur})", amount(order.balance))
    status = {"PAID": "Fully paid", "PARTIAL": "Partly paid", "UNPAID": "Not paid"}.get(order.payment_status)
    if status:
        body += [_line(), _center(f"Payment: {status}")]
    if order.status == "CANCELLED":
        body += [_line(), _center("*** CANCELLED ***")]
    else:
        body += _previous(order, cur)
    return _message(order, receipt_title(order), body, "Please bring this receipt when collecting your clothes.")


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

    body = [
        *_field("Receipt", collection.receipt_no),
        *_field("Date", paid_at.strftime("%d/%m/%Y %H:%M") if paid_at else collection.business_date.strftime("%d/%m/%Y")),
        *_field("Order No", order.order_no),
        *_field("Tag", order.tag_code),
        *_field("Customer", order.customer.customer_name),
        *_field("Mobile", order.customer.mobile),
        *_field("Mode", collection.tran_type),
        *_field("Reference", collection.tran_ref),
        _line(),
        _center("ORDER DETAILS"),
        _line(),
        *_field("Service", _services(order)),
        *_items(order),
        _line("="),
        *_money_row(f"AMOUNT RECEIVED ({cur})", amount(collection.collected_amount)),
    ]
    if collection.discount_amount:
        body += _money_row("DISCOUNT", amount(collection.discount_amount))
    body += [_line("="), *_money_row("Order total", amount(order.total_due))]
    if before > 0:
        body += _money_row("Paid earlier", amount(before))
    if disc_before > 0:
        body += _money_row("Discount earlier", amount(disc_before))
    body += _money_row("This payment", amount(collection.collected_amount))
    if collection.discount_amount:
        body += _money_row("Discount", amount(collection.discount_amount))
    body += _money_row("Paid to date", amount(paid_to_date))
    if disc_to_date > 0 and disc_to_date != collection.discount_amount:
        body += _money_row("Discount to date", amount(disc_to_date))
    body += [_line(), *_money_row(f"{'BALANCE DUE' if balance > 0 else 'BALANCE'} ({cur})", amount(balance)),
             _line(), _center("Fully paid" if balance <= 0 else "Partly paid")]
    if not collection.active:
        body += [_line(), _center("*** VOID ***")]
    elif order.status != "CANCELLED":
        body += _previous(order, cur)
    return _message(order, "INVOICE RECEIPT", body, "Please keep this receipt as proof of payment.")


def share(customer, text: str) -> dict:
    """Response of the whatsapp actions: number, text and the wa.me link (None when the customer has no number)."""
    phone, source = customer_number(customer)
    return {"phone": phone, "number_source": source, "customer_name": customer.customer_name, "text": text,
            "url": f"https://wa.me/{phone}?text={quote(text)}" if phone else None}
