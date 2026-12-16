"""Revenue Controller persistence (MISSION-006).

RevenueSnapshot — the RD §G.3-designed cadence photo of the book (the time
machine 'what changed since Monday' requires; the live rows are overwritten
in place, so history must be captured, never reconstructed).

RevenueReview — one reasoning run: consumed metrics, deterministic insights,
the CRO's read (LLM narrative, explanation only), and the governance link.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class RevenueSnapshot(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "revenue_snapshots"

    fiscal_year: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    # {target, won_to_date, weighted_pipeline, committed_weighted,
    #  open_deals: [{id, name, weighted, expected_close, stage}], ...}
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class RevenueReview(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "revenue_reviews"

    fiscal_year: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    trigger: Mapped[str] = mapped_column(String(40), nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    insights: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    narrative: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_refs: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    agent_decision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_decisions.id", ondelete="SET NULL"),
        nullable=True,
    )
