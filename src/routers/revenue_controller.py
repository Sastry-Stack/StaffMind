"""Revenue Controller HTTP surface (MISSION-006). Reasoning only — nothing
here can change revenue, forecasts, targets, or actuals."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from src.core.deps import CurrentActor, DbSession
from src.services.revenue_controller_service import RevenueControllerService

router = APIRouter(prefix="/api/v1/revenue-controller", tags=["revenue-controller"])


def _review_out(r: Any) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "fiscal_year": r.fiscal_year,
        "trigger": r.trigger,
        "metrics": {k: v for k, v in (r.metrics or {}).items() if k != "open_deals"},
        "open_deal_count": len((r.metrics or {}).get("open_deals") or []),
        "insights": r.insights,
        "narrative": r.narrative,
        "evidence_refs": r.evidence_refs,
        "reviewed_at": r.created_at.isoformat() if r.created_at else None,
    }


@router.get("/review")
async def get_review(
    actor: CurrentActor,
    session: DbSession,
    fiscal_year: int | None = Query(default=None),
) -> dict[str, Any]:
    """Latest review (computes fresh when none exists for the year)."""
    svc = RevenueControllerService(session, actor)
    r = await svc.latest_review(fiscal_year=fiscal_year)
    if r is None:
        r = await svc.review(fiscal_year=fiscal_year, trigger="on_demand")
    return _review_out(r)


@router.post("/review")
async def run_review(
    actor: CurrentActor,
    session: DbSession,
    fiscal_year: int | None = Query(default=None),
) -> dict[str, Any]:
    return _review_out(
        await RevenueControllerService(session, actor).review(
            fiscal_year=fiscal_year, trigger="on_demand"
        )
    )


@router.get("/movement")
async def get_movement(
    actor: CurrentActor,
    session: DbSession,
    fiscal_year: int | None = Query(default=None),
) -> dict[str, Any]:
    return await RevenueControllerService(session, actor).movement(
        fiscal_year=fiscal_year
    )
