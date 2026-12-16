"""FR-R-17 — DigestSubscription model.

One row per (user, digest_type) describing when scheduled digests should
fire. The beat task `dispatch_digests_all_orgs` walks active rows hourly
and sends those whose local-time window is now.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin

DIGEST_TYPES = ("sales_leader_weekly",)


class DigestSubscription(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "digest_subscriptions"
    __table_args__ = (
        UniqueConstraint("user_id", "digest_type", name="uq_digest_sub_user_type"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    digest_type: Mapped[str] = mapped_column(String(40), nullable=False)
    # 0=Monday, 6=Sunday. NULL means daily.
    day_of_week: Mapped[int | None] = mapped_column(Integer, nullable=True)
    local_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    user_timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
