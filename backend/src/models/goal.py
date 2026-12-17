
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
