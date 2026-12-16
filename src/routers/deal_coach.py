"""Deal Coach HTTP surface (MISSION-004).

Reasoning only — nothing here mutates business data. Assessments are
L0 insights with full evidence refs; actions born from coaching flow
through Ask StaffMind / the approval surfaces into the engine.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter

from src.core.deps import CurrentActor, DbSession
from src.services.deal_coach_service import DealCoachService

router = APIRouter(prefix="/api/v1/coach", tags=["deal-coach"])


def _assessment_out(a: Any) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "opportunity_id": str(a.opportunity_id),
        "trigger": a.trigger,
        "signals": a.signals,
        "risks": a.risks,
        "risk_score": a.risk_score,
        "narrative": a.narrative,
        "evidence_refs": a.evidence_refs,
        "assessed_at": a.created_at.isoformat() if a.created_at else None,
    }


@router.get("/opportunities/{opportunity_id}")
async def get_assessment(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID
) -> dict[str, Any]:
    """Latest assessment; computes a fresh one when none exists yet."""
    svc = DealCoachService(session, actor)
    a = await svc.latest(opportunity_id)
    if a is None:
        a = await svc.assess(opportunity_id, trigger="on_demand")
    return _assessment_out(a)


@router.post("/opportunities/{opportunity_id}/assess")
async def reassess(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID
) -> dict[str, Any]:
    return _assessment_out(
        await DealCoachService(session, actor).assess(
            opportunity_id, trigger="on_demand"
        )
    )


@router.get("/worries")
async def worries(actor: CurrentActor, session: DbSession) -> list[dict[str, Any]]:
    return await DealCoachService(session, actor).worry_ranking(limit=5)
