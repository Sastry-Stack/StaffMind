"""Goals / Aspirations + opportunity tag link. Spec: §03.4."""

from __future__ import annotations

import enum
import uuid
from decimal import Decimal

from sqlalchemy import ForeignKey, Integer, PrimaryKeyConstraint, String
from sqlalchemy.dialects.postgresql import ENUM, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class GoalStatus(str, enum.Enum):
    ACTIVE = "active"
    ACHIEVED = "achieved"
    ABANDONED = "abandoned"


class GoalAspiration(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "goals_aspirations"

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    target_tcv: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
    target_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    fiscal_year: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[GoalStatus] = mapped_column(
        ENUM(GoalStatus, values_callable=lambda x: [e.value for e in x], name="goal_status_enum", create_type=True),
        nullable=False,
        server_default=GoalStatus.ACTIVE.value,
        default=GoalStatus.ACTIVE,
    )


class OpportunityGoalTag(Base, TenantMixin):
    """Many-to-many: opportunities ↔ goals_aspirations.

    Carries its own tenant key since Phase 12 (finding H-11). It has TWO
    tenant-keyed parents, and before this the row itself said nothing about
    which organization it belonged to — so a tag could link an opportunity in
    one tenant to a goal in another, and the only thing standing in the way was
    an `assert_in_org` call in one service method.

    `0090_tenant_keys_enforce` adds composite foreign keys onto BOTH parents,
    so the two can no longer disagree: the store rejects such a row rather than
    trusting every future write path to remember the check.

    Note this table was also LISTED in the old TENANT_TABLES while having no
    `org_id` column at all, so the tenancy lint was asserting a property the
    schema could not satisfy."""

    __tablename__ = "opportunity_goal_tags"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False
    )
    goal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("goals_aspirations.id", ondelete="CASCADE"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("opportunity_id", "goal_id", name="pk_opportunity_goal_tags"),
    )
