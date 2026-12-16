"""Ask StaffMind conversation sessions (MISSION-003).

A session is an ongoing working relationship, not a request log: it carries
entity anchors ("we're discussing the Meridian deal") and a rolling topic
summary so no information is asked twice (004 §10). Messages persist the
full turn record: content, validated citations, tool trace, and any proposed
action with its eventual engine-intent link.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class StaffMindSession(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "staffmind_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="New conversation")
    # {"opportunity": "<uuid>", "account": "<uuid>", ...} — the entities under discussion.
    anchors: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    topic_summary: Mapped[str | None] = mapped_column(Text, nullable=True)


class StaffMindMessage(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "staffmind_messages"

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("staffmind_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Overrides TimestampMixin's server-side default DELIBERATELY.
    #
    # `func.now()` is the TRANSACTION timestamp in Postgres, so every row written
    # in one transaction shares it to the microsecond — and a turn writes the
    # user's message and the assistant's reply in the same transaction. With
    # `id` a random uuid4 there was then no tiebreaker at all, so a question and
    # its own answer had no defined order: the transcript could show the reply
    # first, and reading the most recent N could keep one half of a turn and
    # drop the other. A Python-side default is evaluated per row at INSERT, so
    # each message gets its own instant and a conversation has a real sequence.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(12), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    # Honest working: which tools ran, row counts, stripped citations, mode.
    tool_trace: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # A governed action offered by this turn: {action, args, preview} — becomes
    # an engine intent only on explicit confirmation.
    proposed_action: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    action_intent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("action_intents.id", ondelete="SET NULL"), nullable=True
    )
