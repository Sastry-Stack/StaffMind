"""ActionIntent — the Action Execution Engine's record of governed work.

MISSION-002 (closes F-01 for the implemented intent set): every agent- or
NL-originated mutation is a typed intent that flows submit → policy →
(approval) → execute → audit → notify. Agents never mutate domain state
directly (ADR-003; 004-AGENTIC-AI-PLATFORM §5).

The engine deliberately contains no reasoning: it executes wants, it does
not have them.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ENUM, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class IntentStatus(str, enum.Enum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    EXECUTED = "executed"
    REJECTED = "rejected"
    FAILED = "failed"


class ActionIntent(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "action_intents"
    # Idempotency is enforced at the DB, not just in application code — two
    # concurrent identical submits (webhook re-delivery + sweep, double-click
    # approve) can both pass a check-then-insert, so the unique index is the
    # real guarantee (PP-C2).
    __table_args__ = (
        UniqueConstraint("org_id", "idempotency_key", name="uq_action_intents_org_idem"),
    )

    intent_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    # Actor: "human" | "agent"; agent actors carry the agent id (e.g. "scribe")
    # and act on behalf of the on_behalf_of_user (Iron Rule 4 scope source).
    actor_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    actor_agent_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    on_behalf_of_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    subject_type: Mapped[str] = mapped_column(String(40), nullable=False)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    evidence_refs: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[IntentStatus] = mapped_column(
        ENUM(
            IntentStatus,
            values_callable=lambda x: [e.value for e in x],
            name="action_intent_status_enum",
            create_type=True,
        ),
        nullable=False,
        default=IntentStatus.PENDING_APPROVAL,
    )
    # Idempotency: unique per org; resubmits return the existing intent.
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    correlation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("approval_requests.id", ondelete="SET NULL"),
        nullable=True,
    )
    agent_decision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_decisions.id", ondelete="SET NULL"),
        nullable=True,
    )
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
