"""Autonomous Revenue Operations HTTP surface (MVP-5).

The leadership view onto the AI organization that runs the business
continuously: the latest overnight cycle, the operational memory (history),
the prepared per-persona briefs, and an on-demand run. All leadership-gated in
the service; composition only.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from src.core.deps import CurrentActor, DbSession
from src.services.autonomous_ops_service import AutonomousOpsService

router = APIRouter(prefix="/api/v1/operations", tags=["operations"])


@router.get("/latest")
async def latest(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    svc = AutonomousOpsService(session, actor)
    review = await svc.latest()
    if review is None:
        return {"available": False, "note": "No operational cycle has run yet."}
    return {"available": True, **svc.as_dict(review)}


@router.get("/history")
async def history(
    actor: CurrentActor, session: DbSession, limit: int = 30
) -> dict[str, Any]:
    svc = AutonomousOpsService(session, actor)
    rows = await svc.history(limit=limit)
    return {"cycles": [svc.as_dict(r) for r in rows]}


@router.get("/briefing/{persona}")
async def persona_brief(
    persona: str, actor: CurrentActor, session: DbSession
) -> dict[str, Any]:
    return await AutonomousOpsService(session, actor).persona_brief(persona)


@router.post("/run")
async def run_now(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    """On-demand cycle (leadership). The nightly Celery beat runs this
    automatically; this is the manual trigger for a fresh read."""
    svc = AutonomousOpsService(session, actor)
    review = await svc.run_cycle(trigger="on_demand")
    return {"ran": True, **svc.as_dict(review)}
