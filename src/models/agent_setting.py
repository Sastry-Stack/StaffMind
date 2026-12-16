"""AgentSetting — per-org-per-agent enablement + threshold overrides.

Spec: docs/06-intelligence/06.18-agent-builder-ui.md,
      docs/06-intelligence/06.20-agent-acceptance-gates.md, §03.9 data model.

Each row: (org_id, agent_id) → enabled / disabled, confidence threshold
override, acceptance-gate state (beta / ga), cost-ceiling override.

Defaults come from `src/agents/registry.py::REGISTRY[agent_id]`.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ENUM, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class AgentGateState(str, enum.Enum):
    BETA = "beta"
    GA = "ga"


class AgentSetting(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "agent_settings"

    agent_id: Mapped[str] = mapped_column(String(40), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )
    gate_state: Mapped[AgentGateState] = mapped_column(
        ENUM(AgentGateState, values_callable=lambda x: [e.value for e in x], name="agent_gate_state_enum", create_type=True),
        nullable=False,
        server_default=AgentGateState.BETA.value,
        default=AgentGateState.BETA,
    )
    # Threshold overrides — NULL means use registry default.
    confidence_threshold_override: Mapped[Decimal | None] = mapped_column(
        NUMERIC(4, 3), nullable=True,
    )
    acceptance_rate_threshold_override: Mapped[Decimal | None] = mapped_column(
        NUMERIC(4, 3), nullable=True,
    )
    override_rate_ceiling_override: Mapped[Decimal | None] = mapped_column(
        NUMERIC(4, 3), nullable=True,
    )
    cost_ceiling_per_call_usd_override: Mapped[Decimal | None] = mapped_column(
        NUMERIC(10, 4), nullable=True,
    )
    # Last time the gate state transitioned (auto-demote watchdog uses this).
    gate_state_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    gate_state_changed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint("org_id", "agent_id", name="uq_agent_settings_org_agent"),
    )
