
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TimestampMixin

ORG_STATUSES = ("provisioning", "active", "suspended", "archived")

ORG_STATUSES_ADMITTING_USERS = frozenset({"active"})


class Organization(Base, IdMixin, TimestampMixin):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    logo_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="active", default="active", index=True
    )
    status_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status_changed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    is_platform: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    sso_enforced: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    enabled_divisions: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)),
        nullable=False,
        server_default=text("ARRAY['services','staffing']::varchar(16)[]"),
        default=lambda: ["services", "staffing"],
    )

    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="{}",
        default=dict,
    )

    subscription_plan: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        server_default="internal",
        default="internal",
    )

    ai_budget_usd: Mapped[Decimal] = mapped_column(
        NUMERIC(10, 2),
        nullable=False,
        server_default="500.00",
        default=Decimal("500.00"),
    )
    ai_spent_usd: Mapped[Decimal] = mapped_column(
        NUMERIC(10, 2),
        nullable=False,
        server_default="0.00",
        default=Decimal("0.00"),
    )

    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9-]+$'", name="slug_format"),
        CheckConstraint("ai_budget_usd >= 0", name="ai_budget_non_negative"),
        CheckConstraint("ai_spent_usd >= 0", name="ai_spent_non_negative"),
        CheckConstraint(
            "status IN ('provisioning', 'active', 'suspended', 'archived')",
            name="org_status_valid",
        ),
        CheckConstraint(
            "cardinality(enabled_divisions) >= 1 "
            "AND enabled_divisions <@ ARRAY['services','staffing']::varchar(16)[]",
            name="enabled_divisions_valid",
        ),
    )

    @property
    def admits_users(self) -> bool:
        return self.status in ORG_STATUSES_ADMITTING_USERS

    def __repr__(self) -> str:
        return f"<Organization {self.slug}>"
