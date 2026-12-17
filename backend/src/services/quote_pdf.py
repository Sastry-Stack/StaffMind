
from __future__ import annotations

import io
import logging
import re
from datetime import UTC, date, datetime
from decimal import Decimal

DATE_FORMAT = "%B %-d, %Y"

ID_COLOR = "#1F4E79"

log = logging.getLogger("pinacca.quote_pdf")


def fmt_date(d: date) -> str:
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def header_line(quote_number: str, version: int,
                prepared_on: date | datetime) -> str:
    day = prepared_on.date() if isinstance(prepared_on, datetime) else prepared_on
    return (
        f'<font color="{ID_COLOR}"><b>{_esc(quote_number)}</b></font>'
        f" &middot; version {version} &middot; prepared {fmt_date(day)}"
    )


def local_now(tz_name: str | None) -> datetime:
    from zoneinfo import ZoneInfo

    now = datetime.now(UTC)
    if tz_name:
        try:
            return now.astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
        except Exception:
            log.warning("proposal.timezone_unknown", tz=tz_name)
    return now.replace(tzinfo=None)


def render_quote_pdf(
    *,
    quote_number: str,
    version: int,
    account_name: str,
    opportunity_name: str,
    amount: Decimal | float | int | None,
    currency: str,
    validity_until: date | None,
    narrative: str | None,
    org_name: str,
    prepared_by: str | None,
    prepared_on: date | datetime,
    sections: dict[str, str] | None = None,
    offering: str | None = None,
) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"Proposal {quote_number}",
        author=org_name,
        subject=f"Proposal for {account_name}",
    )
    styles = getSampleStyleSheet()
    brand = colors.HexColor("#1F4E79")
    h1 = ParagraphStyle(
        "QuoteTitle", parent=styles["Title"], fontSize=20, leading=24,
        alignment=TA_LEFT, textColor=brand, spaceAfter=2,
    )
    sub = ParagraphStyle(
        "QuoteSub", parent=styles["Normal"], fontSize=9.5, leading=13,
        textColor=colors.HexColor("#666666"),
    )
    body = ParagraphStyle(
        "QuoteBody", parent=styles["Normal"], fontSize=10.5, leading=15,
    )
    section = ParagraphStyle(
        "QuoteSection", parent=styles["Heading2"], fontSize=11, leading=14,
        textColor=brand, spaceBefore=14, spaceAfter=6,
    )

    def esc(text: str) -> str:
        return _esc(text)

    money = "—" if amount is None else f"{currency} {Decimal(str(amount)):,.2f}"

    story: list = [
        Paragraph("Proposal", h1),
        Paragraph(header_line(quote_number, version, prepared_on), sub),
        Spacer(1, 14),
    ]

    facts = [
        ["Prepared for", esc(account_name)],
        ["Total value", money],
    ]
    if offering:
        facts.insert(1, ["Service", esc(offering)])
    if validity_until is not None:
        facts.append(["Valid until", fmt_date(validity_until)])
    if prepared_by:
        facts.append(["Prepared by", esc(prepared_by)])
    facts.append(["From", esc(org_name)])

    table = Table(facts, colWidths=[38 * mm, 118 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica"),
        ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#555555")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, colors.HexColor("#DDE5EE")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(table)

    def _block(heading: str, text: str) -> None:
        story.append(Paragraph(esc(heading), section))
        for para in text.strip().split("\n\n"):
            if para.strip():
                story.append(Paragraph(esc(para.strip()), body))
                story.append(Spacer(1, 6))

    if sections:
        from src.agents.skill_proposal import DOCUMENT_SECTIONS

        for key, heading in DOCUMENT_SECTIONS:
            text = (sections.get(key) or "").strip()
            if text:
                _block(heading, text)
    elif narrative and narrative.strip():
        _block("Scope & approach", narrative)

    story += [
        Spacer(1, 18),
        Paragraph(
            "This proposal is a commercial summary and does not by itself "
            "constitute a contract. Contracting, including terms and "
            "signature, is handled separately.",
            sub,
        ),
    ]

    doc.build(story)
    return buf.getvalue()


def quote_pdf_filename(quote_number: str, version: int) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in quote_number)
    safe = re.sub(r"-{2,}", "-", safe).strip("-")[:60] or "Proposal"
    return f"Proposal-{safe}-v{version}.pdf"
