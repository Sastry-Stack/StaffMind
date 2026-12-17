
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class Contact(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin, DivisionMixin):
    __tablename__ = "contacts"

    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    title: Mapped[str | None] = mapped_column(String(150), nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_system: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    is_decision_maker: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    is_influencer: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    in_buying_committee: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    lifecycle_stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    lead_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    preferred_channel: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_interaction_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    is_hiring_manager: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    contact_department: Mapped[str | None] = mapped_column(String(150), nullable=True)
    reports_to: Mapped[str | None] = mapped_column(String(150), nullable=True)
    team_size: Mapped[str | None] = mapped_column(String(50), nullable=True)
    hires_for: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_source: Mapped[str | None] = mapped_column(String(100), nullable=True)
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    next_follow_up_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    next_follow_up_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
