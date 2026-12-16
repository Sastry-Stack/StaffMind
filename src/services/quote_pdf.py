"""Quote → PDF. The document a proposal email attaches.

Why: `send_proposal` used to deliver the approved paragraph as plain text with
nothing attached, so "send the proposal" produced no proposal. A customer
receiving that has nothing to circulate internally, nothing to sign off, and
nothing to compare against the next version.

Deliberately NOT a CPQ document: `Quote` carries no line items (RD §D — a
light quote, not a configurator), so this renders exactly what the record
holds: identity, the account and deal it belongs to, the value, validity, and
the approved narrative. Rendering more than the data supports would be
fabrication.

reportlab is already a declared dependency (the PDF export path uses it).
"""

from __future__ import annotations

import io
import logging
import re
from datetime import UTC, date, datetime
from decimal import Decimal

#: The proposal's own date convention: "August 7, 2026". ISO is unambiguous but
#: nobody signs a document that says 2026-08-06, and dd/mm vs mm/dd is a coin
#: flip across the reader base. DATE only — a proposal is dated, not
#: timestamped; the minute it was generated is an internal detail that reads as
#: machine output on a customer-facing document. The email body uses the same
#: helper, so a message and the file it carries never disagree.
DATE_FORMAT = "%B %-d, %Y"

#: The brand navy, reused for the identifier so it is findable at a glance.
ID_COLOR = "#1F4E79"

log = logging.getLogger("pinacca.quote_pdf")


def fmt_date(d: date) -> str:
    # %-d / %-I (no zero padding) are glibc; Windows needs %#d / %#I. Build it
    # by hand so the output is identical wherever this runs.
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def header_line(quote_number: str, version: int,
                prepared_on: date | datetime) -> str:
    """The line under the "Proposal" title.

    `quote_number` is the CUSTOMER-FACING reference. It used to be the
    opportunity's `short_id` (`OPP-21D790`), which is our internal key: it means
    nothing to the reader, and publishing a sequential internal identifier on
    every proposal leaks how many deals we run (fixed 2026-08-30, at the org's
    request). It is now the engagement name.

    The reference still leads and is still coloured, for the original reason:
    it is the one thing a reader hunts for when the document comes back to them
    weeks later, and grey 9.5pt text in a row of facts is not findable.
    """
    # A datetime is accepted and reduced to its DATE: the caller converts to
    # the preparer's zone first, which still matters — an IST evening is the
    # previous day in UTC, so the wrong clock prints the wrong date.
    day = prepared_on.date() if isinstance(prepared_on, datetime) else prepared_on
    return (
        f'<font color="{ID_COLOR}"><b>{_esc(quote_number)}</b></font>'
        f" &middot; version {version} &middot; prepared {fmt_date(day)}"
    )



def local_now(tz_name: str | None) -> datetime:
    """Now, in `tz_name` (falling back to UTC), as a naive wall-clock.

    Naive on purpose: the value is only ever formatted for display on the
    document, and carrying an offset invites someone to convert it twice.

    Lives beside the renderer it stamps (moved here 2026-08-30): the send path
    and the preview route both need it, and a service reaching into the engine
    for a date helper is the wrong direction.
    """
    from zoneinfo import ZoneInfo

    now = datetime.now(UTC)
    if tz_name:
        try:
            return now.astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
        except Exception:  # an unknown zone must never break a send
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
    """Return a one-page PDF. Pure: every value is passed in, no DB, no clock
    (`prepared_on` is supplied so the output is reproducible in tests).

    `sections` is the STANDARD document structure (2026-08-30) -- executive
    summary, scope & approach, commercials, validity & next steps -- rendered in
    that fixed order. A section the drafter left empty is OMITTED rather than
    printed as a heading with nothing beneath it: an empty heading reads as a
    mistake, and padding one would be fabrication.

    Optional, and the fallback is not a courtesy: `narrative` is what every
    quote drafted before this existed carries, and what a legacy send still
    supplies. With no sections the document renders exactly as it always did --
    one "Scope & approach" block -- so the change is invisible to old data.
    """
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

    # No "Engagement" row: the engagement name is now the document's own
    # reference line at the top (it replaced the internal opp id), so repeating
    # it here printed the same string twice in the first inch of the page.
    facts = [
        ["Prepared for", esc(account_name)],
        ["Total value", money],
    ]
    # What we are actually proposing to deliver. More use to the reader than an
    # internal reference ever was, and the reason the identifier could be
    # replaced rather than merely hidden.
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
        # Fixed order, defined once in the skill that produces them, so the
        # document cannot disagree with the drafter about what a proposal is.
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
    """Filesystem-safe, informative, stable across resends of a version.

    The FILENAME is customer-facing too -- it lands in their downloads and gets
    forwarded internally. It used to read `Proposal-OPP-21D790-v3.pdf`, so
    hiding the internal id inside the document while printing it on the file
    would have fixed nothing (2026-08-30).

    Collapses runs of separators so a spaced engagement name does not become
    `Proposal-Cloud---Migration-v3.pdf`, and bounds the length because some
    mail clients truncate long attachment names.
    """
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in quote_number)
    safe = re.sub(r"-{2,}", "-", safe).strip("-")[:60] or "Proposal"
    return f"Proposal-{safe}-v{version}.pdf"
