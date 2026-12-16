"""TodayDismissal — a user's dismiss/snooze judgments on Today items
(MISSION-005). Reasons are captured because dismissals are learning signal
(005 §4), never silently discarded."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class TodayDismissal(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "today_dismissals"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fingerprint: Mapped[str] = mapped_column(String(120), nullable=False)
    # done_elsewhere | not_relevant | wrong | snooze
    reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "user_id", "fingerprint", name="uq_today_dismissal"),
    )
