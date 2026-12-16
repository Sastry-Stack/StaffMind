"""Autonomous Revenue Operations persistence (MVP-5).

Spec: docs/transformation/journeys/MVP-5.md (Autonomous Revenue Operations —
business memory of the continuous operating cycle).

OperationsReview — one autonomous operating cycle's memory: the COMPOSED
operational picture (summary numbers consumed from the specialists, never
recomputed), the intelligent escalations raised this cycle, the what-changed
diff versus the previous cycle, a deterministic narrative, and evidence_refs
pointing back to the SOURCE rows (revenue_reviews / deal_assessments /
revenue_snapshots / approvals). It is memory of the composition, not a copy
of the book — history is never recreated.

This is the record Ask StaffMind answers "what changed this week / why is revenue
improving / what decisions were made last month" from, and the record Mission
Control renders as the autonomous-ops block.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class OperationsReview(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "operations_reviews"

    # "nightly_cadence" | "on_demand"
    trigger: Mapped[str] = mapped_column(String(40), nullable=False)
    fiscal_year: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # Headline operational numbers, CONSUMED from the specialists (see
    # autonomous_ops_rules.summarize_operations).
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # Intelligent escalations raised this cycle (each: code, severity, audience,
    # why, evidence, expected_outcome, suggested_action).
    escalations: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    # What changed vs the previous cycle (autonomous_ops_rules.diff_operations).
    changed_since_prev: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    narrative: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Refs back to the source rows this cycle composed (never a copy of them).
    evidence_refs: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
