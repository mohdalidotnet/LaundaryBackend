"""Shared PDF layout for every report.

Page header (every page): tenant logo, tenant + branch details, a rule, then the report name and its
date/parameter line. Page footer: printed by, printed date, "Thank you" and "Page X of Y".
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle

ASSETS = Path(__file__).resolve().parent / "assets"
BRAND = colors.HexColor("#4f46e5")
INK = colors.HexColor("#0f172a")
MUTED = colors.HexColor("#64748b")
RULE = colors.HexColor("#cbd5e1")
ZEBRA = colors.HexColor("#f8fafc")
HEAD_BG = colors.HexColor("#eef2ff")

# Unicode fonts that contain Arabic glyphs (first one found wins); override with REPORT_FONT / REPORT_FONT_BOLD.
# The font shipped in assets/fonts comes first: servers such as Vercel have no system fonts at all, and without
# an Arabic font the PDFs fall back to Helvetica, which cannot draw Arabic.
FONT_CANDIDATES = [
    (str(ASSETS / "fonts" / "DejaVuSans.ttf"), str(ASSETS / "fonts" / "DejaVuSans-Bold.ttf")),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("C:/Windows/Fonts/tahoma.ttf", "C:/Windows/Fonts/tahomabd.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
]
ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")


@lru_cache(maxsize=1)
def fonts() -> tuple[str, str]:
    import os
    custom = os.environ.get("REPORT_FONT"), os.environ.get("REPORT_FONT_BOLD")
    for regular, bold in ([custom] if custom[0] else []) + FONT_CANDIDATES:
        if regular and Path(regular).exists():
            bold = bold if bold and Path(bold).exists() else regular
            pdfmetrics.registerFont(TTFont("FFSans", regular))
            pdfmetrics.registerFont(TTFont("FFSans-Bold", bold))
            return "FFSans", "FFSans-Bold"
    return "Helvetica", "Helvetica-Bold"  # no Unicode font found: Arabic text will not render


def shape(text) -> str:
    """Arabic needs joining + right-to-left ordering before ReportLab draws it."""
    s = "" if text is None else str(text)
    if s and ARABIC.search(s):
        import arabic_reshaper
        from bidi.algorithm import get_display
        s = get_display(arabic_reshaper.reshape(s))
    return s


def amount(v) -> str:
    """Amounts without currency, 2 decimals, thousands separators."""
    return f"{Decimal(v or 0):,.2f}"


def qty(v) -> str:
    d = Decimal(v or 0)
    return f"{d:,.3f}".rstrip("0").rstrip(".") if d % 1 else f"{d:,.0f}"


@dataclass
class Party:
    name: str
    lines: list[str] = field(default_factory=list)


@dataclass
class ReportMeta:
    title: str
    period: str                       # e.g. "From 01 Dec 2026 to 02 Dec 2026"
    tenant: Party
    branch: Party | None              # None = all branches
    printed_by: str
    printed_at: str
    filters: str = ""                 # e.g. "Status: Ready to deliver"
    logo: Path | None = None
    landscape: bool = False


def media_root() -> Path:
    """MEDIA_ROOT, or backend/media when the settings don't define one."""
    root = Path(getattr(settings, "MEDIA_ROOT", "") or Path(settings.BASE_DIR) / "media")
    return root if root.is_absolute() else Path(settings.BASE_DIR) / root


def tenant_logo_file(tenant_id: int) -> Path:
    return media_root() / "logos" / f"tenant_{int(tenant_id)}.png"


def logo_path(tenant_id: int | None) -> Path:
    if tenant_id:
        custom = tenant_logo_file(tenant_id)
        if custom.exists():
            return custom
    return ASSETS / "default_logo.png"


class Styles:
    def __init__(self):
        reg, bold = fonts()
        self.cell = ParagraphStyle("cell", fontName=reg, fontSize=9.2, leading=11.4, textColor=INK)
        self.cell_r = ParagraphStyle("cell_r", parent=self.cell, alignment=TA_RIGHT)
        self.cell_c = ParagraphStyle("cell_c", parent=self.cell, alignment=TA_CENTER)
        self.head = ParagraphStyle("head", fontName=bold, fontSize=9.2, leading=11.4, textColor=BRAND)
        self.head_r = ParagraphStyle("head_r", parent=self.head, alignment=TA_RIGHT)
        self.total = ParagraphStyle("total", fontName=bold, fontSize=9.4, leading=11.6, textColor=INK)
        self.total_r = ParagraphStyle("total_r", parent=self.total, alignment=TA_RIGHT)
        self.section = ParagraphStyle("section", fontName=bold, fontSize=11.5, leading=15, textColor=INK,
                                      spaceBefore=8, spaceAfter=4, keepWithNext=1)
        self.note = ParagraphStyle("note", fontName=reg, fontSize=8.8, leading=11, textColor=MUTED, alignment=TA_LEFT)
        self.empty = ParagraphStyle("empty", fontName=reg, fontSize=10, leading=14, textColor=MUTED,
                                    alignment=TA_CENTER, spaceBefore=20)


def P(text, style) -> Paragraph:
    return Paragraph(escape(shape(text)).replace("\n", "<br/>"), style)


class Col:
    """A table column: header, width in mm, alignment ('l' | 'r' | 'c')."""

    def __init__(self, header: str, width: float, align: str = "l"):
        self.header, self.width, self.align = header, width, align


def data_table(st: Styles, cols: list[Col], rows: list[list], total: list | None = None, avail_mm: float = 182) -> Table:
    """Zebra table; header repeats on every page; optional bold total row. Widths scale to the frame."""
    scale = avail_mm / sum(c.width for c in cols)
    widths = [c.width * scale * mm for c in cols]

    def cell(v, c: Col, bold=False):
        if isinstance(v, Paragraph):
            return v
        if bold:
            return P(v, st.total_r if c.align == "r" else st.total)
        return P(v, st.cell_r if c.align == "r" else st.cell_c if c.align == "c" else st.cell)

    data = [[P(c.header, st.head_r if c.align == "r" else st.head) for c in cols]]
    data += [[cell(v, c) for v, c in zip(r, cols)] for r in rows]
    if total:
        data.append([cell(v, c, bold=True) for v, c in zip(total, cols)])
    t = Table(data, colWidths=widths, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), HEAD_BG),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, BRAND),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.6),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    for i in range(1, len(rows) + 1):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), ZEBRA))
        style.append(("LINEBELOW", (0, i), (-1, i), 0.25, RULE))
    if total:
        style += [("LINEABOVE", (0, -1), (-1, -1), 0.9, INK), ("BACKGROUND", (0, -1), (-1, -1), HEAD_BG)]
        # let the total label run across the empty cells next to it
        span = 0
        while span + 1 < len(total) and total[span + 1] in ("", None):
            span += 1
        if span:
            style.append(("SPAN", (0, -1), (span, -1)))
    t.setStyle(TableStyle(style))
    return t


class _NumberedCanvas(rl_canvas.Canvas):
    """Defers page output so the footer can print 'Page X of Y'."""

    def __init__(self, *args, meta: ReportMeta, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved = []
        self._meta = meta

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            _draw_footer(self, self._meta, self._pageNumber, total)
            super().showPage()
        super().save()


HEADER_H = 50 * mm
FOOTER_H = 16 * mm
MARGIN = 12 * mm


def _draw_header(c: rl_canvas.Canvas, meta: ReportMeta, page_w: float, page_h: float):
    reg, bold = fonts()
    top = page_h - MARGIN
    logo_size = 22 * mm
    x_text = MARGIN
    if meta.logo and meta.logo.exists():
        try:
            img = ImageReader(str(meta.logo))
            iw, ih = img.getSize()
            ratio = min(logo_size / iw, logo_size / ih)
            w, h = iw * ratio, ih * ratio
            c.drawImage(img, MARGIN, top - h, w, h, mask="auto")
            x_text = MARGIN + w + 5 * mm
        except Exception:  # a broken logo file must never stop a report
            pass

    y = top - 5 * mm
    c.setFillColor(INK)
    c.setFont(bold, 14.5)
    c.drawString(x_text, y, shape(meta.tenant.name))
    y -= 5.2 * mm
    c.setFont(bold, 9.5)
    c.setFillColor(BRAND)
    c.drawString(x_text, y, shape(f"Branch: {meta.branch.name}" if meta.branch else "All branches"))
    c.setFont(reg, 8.2)
    c.setFillColor(MUTED)
    details = (meta.branch.lines if meta.branch and meta.branch.lines else []) or meta.tenant.lines
    for line in details[:4]:
        y -= 4 * mm
        c.drawString(x_text, y, shape(line))

    rule_y = page_h - MARGIN - 31 * mm
    c.setStrokeColor(BRAND)
    c.setLineWidth(1.1)
    c.line(MARGIN, rule_y, page_w - MARGIN, rule_y)

    c.setFillColor(INK)
    c.setFont(bold, 13)
    c.drawCentredString(page_w / 2, rule_y - 7 * mm, shape(meta.title))
    c.setFont(reg, 8.8)
    c.setFillColor(MUTED)
    sub = meta.period + (f"   ·   {meta.filters}" if meta.filters else "")
    c.drawCentredString(page_w / 2, rule_y - 12 * mm, shape(sub))


def _draw_footer(c: rl_canvas.Canvas, meta: ReportMeta, page: int, total: int):
    reg, bold = fonts()
    page_w = c._pagesize[0]
    y = MARGIN + 6 * mm
    c.saveState()
    c.setStrokeColor(RULE)
    c.setLineWidth(0.6)
    c.line(MARGIN, y + 4 * mm, page_w - MARGIN, y + 4 * mm)
    c.setFont(reg, 7.8)
    c.setFillColor(MUTED)
    c.drawString(MARGIN, y, shape(f"Printed by: {meta.printed_by}"))
    c.drawString(MARGIN, y - 3.8 * mm, f"Printed on: {meta.printed_at}")
    c.setFont(bold, 9)
    c.setFillColor(BRAND)
    c.drawCentredString(page_w / 2, y - 1.8 * mm, "Thank you")
    c.setFont(reg, 7.8)
    c.setFillColor(MUTED)
    c.drawRightString(page_w - MARGIN, y - 1.8 * mm, f"Page {page} of {total}")
    c.restoreState()


def frame_width_mm(meta: ReportMeta) -> float:
    w = (landscape(A4) if meta.landscape else A4)[0]
    return (w - 2 * MARGIN) / mm - 1


def render(meta: ReportMeta, story: list) -> bytes:
    pagesize = landscape(A4) if meta.landscape else A4
    page_w, page_h = pagesize
    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=pagesize, title=meta.title, author=meta.tenant.name,
                          subject=meta.period, creator="FreshFold",
                          leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN + HEADER_H,
                          bottomMargin=MARGIN + FOOTER_H)
    frame = Frame(MARGIN, MARGIN + FOOTER_H, page_w - 2 * MARGIN, page_h - 2 * MARGIN - HEADER_H - FOOTER_H,
                  id="body", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="report", frames=[frame],
                                       onPage=lambda c, d: _draw_header(c, meta, page_w, page_h))])
    if not story:
        story = [Paragraph("No records for the selected parameters.", Styles().empty)]
    doc.build(story, canvasmaker=lambda *a, **k: _NumberedCanvas(*a, meta=meta, **k))
    return buf.getvalue()


__all__ = ["Col", "P", "Party", "ReportMeta", "Spacer", "Styles", "amount", "data_table", "frame_width_mm",
           "logo_path", "qty", "render", "shape"]
