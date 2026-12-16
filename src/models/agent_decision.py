"""Agent decision log + integration health. Spec: §03.9, §03.10."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class HitlStatus(str, enum.Enum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    OVERRIDDEN = "overridden"


class CircuitState(str, enum.Enum):
    CLOSED = "closed"
    HALF_OPEN = "half_open"
    OPEN = "open"


class NotificationChannel(str, enum.Enum):
    TEAMS = "teams"
    EMAIL = "email"
    IN_APP = "in_app"


class NotificationStatus(str, enum.Enum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    READ = "read"


class AgentDecision(Base, IdMixin, TenantMixin, TimestampMixin):
    """Drives §06.20 acceptance gates. Iron Rule 5 audit trail."""

    __tablename__ = "agent_decisions"

    agent_id: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    agent_version: Mapped[str] = mapped_column(String(20), nullable=False)
    triggered_by: Mapped[str] = mapped_column(String(50), nullable=False)
    input_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    output: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    confidence: Mapped[float] = mapped_column(NUMERIC(4, 3), nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    llm_provider: Mapped[str] = mapped_column(String(50), nullable=False)
    llm_cost_usd: Mapped[Decimal | None] = mapped_column(NUMERIC(10, 4), nullable=True)
    hitl_status: Mapped[HitlStatus] = mapped_column(
        ENUM(HitlStatus, values_callable=lambda x: [e.value for e in x], name="hitl_status_enum", create_type=True),
        nullable=False,
        server_default=HitlStatus.NOT_REQUIRED.value,
        default=HitlStatus.NOT_REQUIRED,
    )
    hitl_decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    hitl_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    linked_entity_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    linked_entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # MISSION-002 — AgentDecision v2 governance stamps (004 §8): prompt and
    # model versions for replay/eval; input hash for dedup and audit.
    prompt_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_agent_decisions_confidence_range"),
    )


class Notification(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "notifications"

    recipient_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[NotificationChannel] = mapped_column(
        ENUM(NotificationChannel, values_callable=lambda x: [e.value for e in x], name="notification_channel_enum", create_type=True), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    linked_entity_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    linked_entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[NotificationStatus] = mapped_column(
        ENUM(NotificationStatus, values_callable=lambda x: [e.value for e in x], name="notification_status_enum", create_type=True),
        nullable=False,
        server_default=NotificationStatus.PENDING.value,
        default=NotificationStatus.PENDING,
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TeamsChannel(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "teams_channels"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    teams_channel_id: Mapped[str] = mapped_column(String(100), nullable=False)
    channel_name: Mapped[str] = mapped_column(String(150), nullable=False)
    is_archived: Mapped[bool] = mapped_column(nullable=False, server_default="false", default=False)


class IntegrationHealth(Base, IdMixin, TenantMixin, TimestampMixin):
    """Iron Rule 8 — per-integration circuit state."""

    __tablename__ = "integration_health"

    integration_name: Mapped[str] = mapped_column(String(50), nullable=False)
    circuit_state: Mapped[CircuitState] = mapped_column(
        ENUM(CircuitState, values_callable=lambda x: [e.value for e in x], name="circuit_state_enum", create_type=True),
        nullable=False,
        server_default=CircuitState.CLOSED.value,
        default=CircuitState.CLOSED,
    )
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_streak: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    degraded_mode_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "integration_name", name="uq_integration_health_org_name"),
    )
