"""Quote — the deliberately-light commercial proposal (RD §D, NOT CPQ).

One row per proposal version against an opportunity. The narrative is
AI-drafted (real LLM with a deterministic fallback, AgentDecision-stamped);
SEND is customer-visible and therefore L1-gated through the Action
Execution Engine (`send_proposal`). Line items (§D QuoteLine ↔ ValueElement)
are deferred — see the migration note; the headline `amount` carries the
commercial value for MVP-1.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import ENUM, JSONB, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class QuoteStatus(str, enum.Enum):
    DRAFT = "draft"            # generated, internal
    SENT = "sent"             # approved + sent to the customer (L1)
    ACCEPTED = "accepted"     # customer accepted in principle
    DECLINED = "declined"     # customer declined
    SUPERSEDED = "superseded"  # a newer version replaced it


class Quote(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin):
    """A light commercial proposal (RD §D — NOT CPQ).

    SoftDeleteMixin, never a hard delete (CLAUDE.md rule 13): a DRAFT created
    by mistake must be discardable, but the version chain IS the negotiation
    history, so a row that was ever sent has to stay recoverable and auditable.
    `QuoteService.discard_draft` enforces the draft-only rule; every read
    filters `is_deleted`.
    """

    __tablename__ = "quotes"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[QuoteStatus] = mapped_column(
        ENUM(
            QuoteStatus,
            values_callable=lambda x: [e.value for e in x],
            name="quote_status_enum",
            create_type=True,
        ),
        nullable=False,
        server_default=QuoteStatus.DRAFT.value,
        default=QuoteStatus.DRAFT,
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(NUMERIC(14, 2), nullable=False)
    # The DOCUMENT body. Kept as-is: every existing row has one, the PDF still
    # falls back to it, and `preview_narrative` still returns it. The columns
    # below are the enrichment, never a replacement (2026-08-30).
    narrative: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The document's standard sections, keyed by `skill_proposal
    #: .DOCUMENT_SECTIONS`. Null on every pre-existing quote, which is exactly
    #: why the renderer treats it as optional.
    document_sections: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    #: The COVERING EMAIL — a separate artefact from the document, because
    #: until now `submit_send` did `body = quote.narrative` and shipped the
    #: document text as the email body.
    email_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    artifact_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    validity_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    declined_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
