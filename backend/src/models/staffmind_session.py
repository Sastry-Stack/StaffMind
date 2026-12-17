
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
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(12), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    tool_trace: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    proposed_action: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    action_intent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("action_intents.id", ondelete="SET NULL"), nullable=True
    )
