"""AGT-14 Shortfall Brief -> PDF. Same reportlab dependency quote_pdf.py
already declares — no new library for a second document type.

Renders the STORED decision's markdown verbatim (headings, bold, inline
code, bullet/numbered lists, plain paragraphs) — never a re-summarized or
re-derived version, so the PDF and the on-screen dropdown can never drift
apart; both read the same `brief_markdown` string.
"""

from __future__ import annotations

import io
import re
from datetime import datetime


def _inline(text: str) -> str:
    """Escape then apply the small inline-markdown subset AGT-14 emits —
    **bold** and `code` — onto the HTML-like tags reportlab's Paragraph
    understands."""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`([^`]+)`", r'<font face="Courier">\1</font>', text)
    return text


def render_shortfall_brief_pdf(
    markdown_text: str,
    *,
    fiscal_year: int,
    quarter: int,
    org_name: str,
) -> bytes:
    """Return a PDF line-rendering of `markdown_text`. Pure: every value is
    passed in, no DB, no clock."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        ListFlowable,
        ListItem,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
    )

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"Shortfall Brief — FY{fiscal_year} Q{quarter}",
        author=org_name,
    )
    styles = getSampleStyleSheet()
    brand = colors.HexColor("#1F4E79")
    h1 = ParagraphStyle(
        "BriefH1", parent=styles["Title"], fontSize=17, leading=21,
        alignment=TA_LEFT, textColor=brand, spaceAfter=6,
    )
    h2 = ParagraphStyle(
        "BriefH2", parent=styles["Heading2"], fontSize=12, leading=15,
        textColor=brand, spaceBefore=12, spaceAfter=4,
    )
    body = ParagraphStyle(
        "BriefBody", parent=styles["Normal"], fontSize=10, leading=14,
        spaceAfter=6,
    )

    story: list = []
    list_items: list[str] = []
    list_kind: str | None = None  # "bullet" | "number"

    def flush_list() -> None:
        nonlocal list_items, list_kind
        if list_items:
            story.append(ListFlowable(
                [ListItem(Paragraph(_inline(t), body)) for t in list_items],
                bulletType="bullet" if list_kind == "bullet" else "1",
                leftIndent=14,
            ))
            list_items = []
            list_kind = None

    for raw_line in markdown_text.strip().split("\n"):
        line = raw_line.strip()
        if not line:
            flush_list()
            continue
        if line.startswith("## "):
            flush_list()
            story.append(Paragraph(_inline(line[3:]), h2))
        elif line.startswith("# "):
            flush_list()
            story.append(Paragraph(_inline(line[2:]), h1))
        elif re.match(r"^[-*]\s+", line):
            if list_kind != "bullet":
                flush_list()
            list_kind = "bullet"
            list_items.append(re.sub(r"^[-*]\s+", "", line))
        elif re.match(r"^\d+\.\s+", line):
            if list_kind != "number":
                flush_list()
            list_kind = "number"
            list_items.append(re.sub(r"^\d+\.\s+", "", line))
        else:
            flush_list()
            story.append(Paragraph(_inline(line), body))
    flush_list()

    if not story:
        story.append(Paragraph("(empty brief)", body))
    story.insert(0, Spacer(1, 0))
    doc.build(story)
    return buf.getvalue()


def shortfall_brief_pdf_filename(
    fiscal_year: int, quarter: int, generated_at: datetime,
) -> str:
    return f"shortfall-brief-fy{fiscal_year}-q{quarter}-{generated_at.date().isoformat()}.pdf"
