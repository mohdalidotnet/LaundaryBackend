"""Order receipt for 80 mm thermal printers.

One continuous page, 80 mm wide and exactly as tall as the content, black only.
Header (always printed): logo, tenant, branch, address / phone / tax lines.
Footer (always printed): thank-you note ("Thank you for your co-operation!"), collection reminder, printed by / printed on.
Below the footer: a QR code of the branch's map location (latitude / longitude), when the branch has one.
Below the total: advance paid (with payment modes) and the balance, then the customer's previous balance (the total
still unpaid on their earlier orders).
"""
from __future__ import annotations

import io
from decimal import Decimal
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.platypus.flowables import HRFlowable

from apps.administration.models import Tenant

from .pdf import amount, fonts, logo_path, qty, shape

PAGE_W = 80 * mm
MARGIN_X = 2 * mm
MARGIN_Y = 4 * mm
FRAME_PAD = 6  # SimpleDocTemplate's frame keeps 6 pt padding on each side
BODY_W = PAGE_W - 2 * MARGIN_X - 2 * FRAME_PAD  # ≈ 72 mm, the printable width of 80 mm thermal paper
BLACK = colors.black


def _styles():
    reg, bold = fonts()
    s = {
        "shop": ParagraphStyle("shop", fontName=bold, fontSize=12, leading=14, alignment=TA_CENTER),
        "center": ParagraphStyle("center", fontName=reg, fontSize=7.6, leading=9.4, alignment=TA_CENTER),
        "center_b": ParagraphStyle("center_b", fontName=bold, fontSize=8.4, leading=10.4, alignment=TA_CENTER),
        "title": ParagraphStyle("title", fontName=bold, fontSize=10.5, leading=13, alignment=TA_CENTER),
        "l": ParagraphStyle("l", fontName=reg, fontSize=8, leading=9.8, alignment=TA_LEFT),
        "lb": ParagraphStyle("lb", fontName=bold, fontSize=8, leading=9.8, alignment=TA_LEFT),
        "r": ParagraphStyle("r", fontName=reg, fontSize=8, leading=9.8, alignment=TA_RIGHT),
        "rb": ParagraphStyle("rb", fontName=bold, fontSize=8, leading=9.8, alignment=TA_RIGHT),
        "local": ParagraphStyle("local", fontName=reg, fontSize=8.4, leading=10.4, alignment=TA_LEFT),
        "big_l": ParagraphStyle("big_l", fontName=bold, fontSize=10.5, leading=13, alignment=TA_LEFT),
        "big_r": ParagraphStyle("big_r", fontName=bold, fontSize=10.5, leading=13, alignment=TA_RIGHT),
    }
    for st in s.values():
        st.textColor = BLACK
    return s


def _p(text, style):
    return Paragraph(escape(shape(text)).replace("\n", "<br/>"), style)


def _rule(dashed=True, before=3, after=3):
    return HRFlowable(width="100%", thickness=0.6, color=BLACK, dash=(2, 1.5) if dashed else None,
                      spaceBefore=before, spaceAfter=after)


def _kv(rows, st, label_w=0.38):
    """Two-column label/value table spanning the receipt width."""
    data = [[_p(k, st["l"]), _p(v, st["lb"])] for k, v in rows if v not in (None, "")]
    if not data:
        return Spacer(1, 0)
    t = Table(data, colWidths=[BODY_W * label_w, BODY_W * (1 - label_w)])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0.6),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 0.6)]))
    return t


def _totals(rows, st):
    """Right-aligned money rows; a row is (label, value, emphasis) with emphasis in {None, 'bold', 'big'}."""
    data, style = [], [("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                       ("TOPPADDING", (0, 0), (-1, -1), 0.8), ("BOTTOMPADDING", (0, 0), (-1, -1), 0.8),
                       ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
    for i, (label, value, emph) in enumerate(rows):
        ls, rs = {"big": ("big_l", "big_r"), "bold": ("lb", "rb")}.get(emph, ("l", "r"))
        data.append([_p(label, st[ls]), _p(value, st[rs])])
        if emph == "big":
            style += [("LINEABOVE", (0, i), (-1, i), 0.8, BLACK), ("LINEBELOW", (0, i), (-1, i), 0.8, BLACK),
                      ("TOPPADDING", (0, i), (-1, i), 2.5), ("BOTTOMPADDING", (0, i), (-1, i), 2.5)]
    t = Table(data, colWidths=[BODY_W * 0.55, BODY_W * 0.45])
    t.setStyle(TableStyle(style))
    return t


def _party_lines(obj, phone_fields):
    lines = []
    if getattr(obj, "address", None):
        lines.append(obj.address.replace("\n", ", "))
    bits = []
    if getattr(obj, "pobox", None):
        bits.append(f"P.O. Box {obj.pobox}")
    phones = " / ".join(p for p in (getattr(obj, f, None) for f in phone_fields) if p)
    if phones:
        bits.append(f"Tel: {phones}")
    if bits:
        lines.append("  ·  ".join(bits))
    if getattr(obj, "email", None):
        lines.append(obj.email)
    ids = [f"Tax No: {obj.tax_no}" if obj.tax_no else "", f"CR No: {obj.cr_no}" if obj.cr_no else ""]
    if any(ids):
        lines.append("  ·  ".join(i for i in ids if i))
    return lines


def _header(order, tenant, st, title="ORDER RECEIPT"):
    out = []
    logo = logo_path(order.tenant_id)
    if logo and logo.exists():
        try:
            img = Image(str(logo))
            ratio = min(18 * mm / img.imageWidth, 18 * mm / img.imageHeight)
            img.drawWidth, img.drawHeight = img.imageWidth * ratio, img.imageHeight * ratio
            img.hAlign = "CENTER"
            out += [img, Spacer(1, 2)]
        except Exception:  # a broken logo must never stop the receipt
            pass
    out.append(_p(tenant.legal_name or tenant.tenant_name if tenant else "Laundry", st["shop"]))
    branch = order.inst
    if branch:
        out.append(_p(branch.inst_name, st["center_b"]))
    lines = (_party_lines(branch, ["phone1", "mobile"]) if branch else []) or (
        _party_lines(tenant, ["phone"]) if tenant else [])
    out += [_p(line, st["center"]) for line in lines[:5]]
    out += [_rule(dashed=False, before=4, after=3), _p(title, st["title"]), Spacer(1, 2)]
    return out


def _items(order, st):
    details = list(order.details.all())
    cols = [BODY_W * 0.46, BODY_W * 0.12, BODY_W * 0.19, BODY_W * 0.23]
    # column headings in English with the Arabic below
    heads = [("Item", "الصنف", "lb"), ("Qty", "الكمية", "rb"), ("Rate", "السعر", "rb"), ("Amount", "المبلغ", "rb")]
    data = [[[_p(en, st[sty]), _p(ar, st[sty])] for en, ar, sty in heads]]
    for d in details:
        # item name, with the local (e.g. Arabic) name on the line below when the item has one
        name = [_p(d.item.item_name if d.item else "", st["l"])]
        local = (d.item.local_name or "").strip() if d.item else ""
        if local and local != d.item.item_name:
            name.append(_p(local, st["local"]))
        data.append([name, _p(qty(d.nos), st["r"]), _p(amount(d.unit_price), st["r"]),
                     _p(amount(d.line_base + d.service_adjustment), st["r"])])
    t = Table(data, colWidths=cols, repeatRows=1)
    t.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 1),
        ("TOPPADDING", (0, 0), (-1, -1), 1.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, BLACK),
    ]))
    pieces = sum((d.nos for d in details), Decimal(0))
    return [t, _rule(before=2, after=2),
            _kv([("Lines / pieces", f"{len(details)} / {qty(pieces)}")], st, label_w=0.5)]


def _payments(order, st):
    active = [c for c in order.collections.all() if c.active]
    modes = sorted({c.tran_type for c in active if c.collected_amount > 0})
    rows = [("Sub total", amount(order.item_total), None)]
    if order.service_amount:
        rows.append(("Service adj.", amount(order.service_amount), None))
    if order.tax_amount:
        rows.append(("Tax", amount(order.tax_amount), None))
    rows.append(("TOTAL", amount(order.total_due), "big"))
    discount = sum((c.discount_amount for c in active), Decimal(0))
    if discount > 0:
        rows.append(("Discount", amount(discount), "bold"))
    if order.advance and order.advance > 0:
        label = "Advance paid" + (f" ({', '.join(modes)})" if modes else "")
        rows.append((label, amount(order.advance), "bold"))
    rows.append(("BALANCE DUE" if order.balance > 0 else "BALANCE", amount(order.balance), "big"))
    out = [_totals(rows, st)]
    status = {"PAID": "Fully paid", "PARTIAL": "Partly paid", "UNPAID": "Not paid"}.get(order.payment_status)
    if status:
        out += [Spacer(1, 2), _p(f"Payment: {status}", st["center_b"])]
    return out


def previous_unpaid(order):
    """The customer's earlier orders (before this one) that are not fully paid, oldest first. Cancelled orders are
    left out. Orders put on credit count too: their balance stays on the order until it is collected."""
    from ..models import Order

    return list(Order.objects.filter(customer_id=order.customer_id, order_id__lt=order.order_id, balance__gt=0)
                .exclude(status="CANCELLED").order_by("order_id").only("order_id", "order_no", "order_date", "balance"))


def _previous(order, current_balance, st):
    """Previous balance: one line with the total still unpaid on the customer's earlier orders (no order list)."""
    prev = previous_unpaid(order)
    if not prev:
        return []
    total = sum((o.balance for o in prev), Decimal(0))
    return [Spacer(1, 3), _totals([("Previous balance", amount(total), "bold")], st)]


def _footer(printed_by, printed_at, st, note="Please bring this receipt when collecting your clothes."):
    return [
        _rule(before=5, after=3),
        _p("Thank you for your co-operation!", st["center_b"]),
        _p(note, st["center"]),
        Spacer(1, 3),
        _p(f"Printed by: {printed_by}", st["center"]),
        _p(f"Printed on: {printed_at}", st["center"]),
    ]


QR_SIZE = 26 * mm  # big enough for a phone camera on thermal paper


def location_url(branch):
    """Google Maps link to the branch's map pin, or None when the branch has no latitude / longitude."""
    lat, lng = getattr(branch, "latitude", None), getattr(branch, "longitude", None)
    if lat is None or lng is None or (lat == 0 and lng == 0):
        return None
    return f"https://www.google.com/maps/search/?api=1&query={float(lat):.7f},{float(lng):.7f}"


def _location_qr(branch, st):
    """QR code of the branch location, printed at the bottom of the receipt."""
    url = location_url(branch)
    if not url:
        return []
    widget = QrCodeWidget(url, barLevel="M")
    widget.barFillColor = widget.barStrokeColor = BLACK
    x0, y0, x1, y1 = widget.getBounds()
    w, h = x1 - x0, y1 - y0
    drawing = Drawing(QR_SIZE, QR_SIZE, transform=[QR_SIZE / w, 0, 0, QR_SIZE / h, 0, 0])
    drawing.add(widget)
    drawing.hAlign = "CENTER"
    return [_rule(before=4, after=3), _p("Scan for our location", st["center_b"]), Spacer(1, 2), drawing]


def receipt_title(order):
    """ORDER RECEIPT until money is paid on the order; INVOICE RECEIPT once any amount has been paid."""
    return "INVOICE RECEIPT" if order.advance and order.advance > 0 else "ORDER RECEIPT"


def render_receipt(order, printed_by: str) -> bytes:
    st = _styles()
    tenant = Tenant.objects.filter(pk=order.tenant_id).first()
    now = timezone.localtime()
    details = list(order.details.all())
    services = sorted({d.service_type.service_type_name for d in details if d.service_type})
    created = timezone.localtime(order.created_at) if order.created_at else None

    story = _header(order, tenant, st, title=receipt_title(order))
    story.append(_kv([
        ("Order No", order.order_no),
        ("Tag", order.tag_code),
        ("Date", created.strftime("%d/%m/%Y %H:%M") if created else order.order_date.strftime("%d/%m/%Y")),
        ("Customer", order.customer.customer_name),
        ("Mobile", order.customer.mobile),
        ("Service", ", ".join(services)),
        ("Delivery on", order.delivery_on.strftime("%d/%m/%Y") if order.delivery_on else None),
    ], st))
    story.append(_rule(before=3, after=2))
    story += _items(order, st)
    story.append(Spacer(1, 2))
    story += _payments(order, st)
    if order.status == "CANCELLED":
        story += [Spacer(1, 3), _p("*** CANCELLED ***", st["title"])]
    else:
        story += _previous(order, order.balance, st)
    story += _footer(printed_by, now.strftime("%d/%m/%Y %H:%M"), st)
    story += _location_qr(order.inst, st)
    return _build(story, f"Receipt {order.order_no}", tenant)


def _build(story, title, tenant) -> bytes:
    # page height = content height, so the thermal printer cuts right after the footer
    height = 2 * MARGIN_Y
    for f in story:
        _, h = f.wrap(BODY_W, 10_000)
        height += h + f.getSpaceBefore() + f.getSpaceAfter()
    height += 6 * mm  # safety slack for rounding between wrap passes

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=(PAGE_W, height), leftMargin=MARGIN_X, rightMargin=MARGIN_X,
                            topMargin=MARGIN_Y, bottomMargin=MARGIN_Y, title=title,
                            author=tenant.tenant_name if tenant else "", creator="FreshFold")
    doc.build(story)
    return buf.getvalue()


def render_payment_receipt(collection, printed_by: str) -> bytes:
    """Invoice receipt (one collection against an order, with the order's items), 80 mm thermal, same header/footer
    as the order receipt."""
    st = _styles()
    order = collection.order
    tenant = Tenant.objects.filter(pk=order.tenant_id).first()
    now = timezone.localtime()
    paid_at = timezone.localtime(collection.collected_date) if collection.collected_date else None
    active = [c for c in order.collections.all() if c.active]
    # what had been paid before this payment, to show the order's position at the time of the receipt
    earlier = [c for c in active if c.collection_id < collection.collection_id]
    before = sum((c.collected_amount for c in earlier), Decimal(0))
    disc_before = sum((c.discount_amount for c in earlier), Decimal(0))
    paid_to_date = before + (collection.collected_amount if collection.active else 0)
    disc_to_date = disc_before + (collection.discount_amount if collection.active else 0)
    balance = order.total_due - paid_to_date - disc_to_date

    story = _header(order, tenant, st, title="INVOICE RECEIPT")
    story.append(_kv([
        ("Receipt No", collection.receipt_no),
        ("Date", paid_at.strftime("%d/%m/%Y %H:%M") if paid_at else collection.business_date.strftime("%d/%m/%Y")),
        ("Order No", order.order_no),
        ("Tag", order.tag_code),
        ("Customer", order.customer.customer_name),
        ("Mobile", order.customer.mobile),
        ("Payment mode", collection.tran_type),
        ("Reference", collection.tran_ref),
    ], st))
    # order details right after the payment mode: the items of the order this payment is for
    details = list(order.details.all())
    services = sorted({d.service_type.service_type_name for d in details if d.service_type})
    story.append(_rule(before=3, after=2))
    story.append(_p("Order details", st["center_b"]))
    story.append(Spacer(1, 2))
    if services:
        story.append(_kv([("Service", ", ".join(services))], st))
        story.append(Spacer(1, 2))
    story += _items(order, st)
    story.append(_rule(before=2, after=2))
    story.append(Spacer(1, 3))
    received = [("AMOUNT RECEIVED", amount(collection.collected_amount), "big")]
    if collection.discount_amount:
        received.append(("DISCOUNT", amount(collection.discount_amount), "bold"))
    story.append(_totals(received, st))
    story.append(Spacer(1, 4))
    rows = [("Order total", amount(order.total_due), None)]
    if before > 0:
        rows.append(("Paid earlier", amount(before), None))
    if disc_before > 0:
        rows.append(("Discount earlier", amount(disc_before), None))
    rows.append(("This payment", amount(collection.collected_amount), None))
    if collection.discount_amount:
        rows.append(("Discount", amount(collection.discount_amount), None))
    rows.append(("Paid to date", amount(paid_to_date), "bold"))
    if disc_to_date > 0 and disc_to_date != collection.discount_amount:
        rows.append(("Discount to date", amount(disc_to_date), "bold"))
    rows.append(("BALANCE DUE" if balance > 0 else "BALANCE", amount(balance), "big"))
    story.append(_totals(rows, st))
    story += [Spacer(1, 2), _p("Fully paid" if balance <= 0 else "Partly paid", st["center_b"])]
    if not collection.active:
        story += [Spacer(1, 3), _p("*** VOID ***", st["title"])]
    elif order.status != "CANCELLED":
        story += _previous(order, balance, st)
    story += _footer(printed_by, now.strftime("%d/%m/%Y %H:%M"), st,
                     note="Please keep this receipt as proof of payment.")
    story += _location_qr(order.inst, st)
    return _build(story, f"Invoice receipt {collection.receipt_no}", tenant)
