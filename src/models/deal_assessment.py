"""DealAssessment — the Deal Coach's persisted judgment (MISSION-004).

One row per assessment run: deterministic signals + evidence-cited risks
(coach_rules), the narrative "sales director's read" (LLM, explanation
only), and the governance link to its AgentDecision. History is kept —
risk trend is the diff between consecutive assessments.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class DealAssessment(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "deal_assessments"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # meeting_processed | stage_changed | on_demand
    trigger: Mapped[str] = mapped_column(String(40), nullable=False)
    signals: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    risks: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    risk_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    narrative: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_refs: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    agent_decision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_decisions.id", ondelete="SET NULL"),
        nullable=True,
    )
