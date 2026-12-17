
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from src.core.deps import CurrentActor, DbSession
from src.core.rate_limit import rate_limit_per_actor
from src.services.revenue_intelligence_service import RevenueIntelligenceService

router = APIRouter(prefix="/api/v1/revenue-intelligence", tags=["revenue-intelligence"])


@router.get("/briefing")
async def briefing(
    actor: CurrentActor, session: DbSession, fiscal_year: int | None = None
) -> dict[str, Any]:
    return await RevenueIntelligenceService(session, actor).briefing(fiscal_year=fiscal_year)


@router.post(
    "/briefing/refresh",
    dependencies=[Depends(rate_limit_per_actor("revenue-briefing-refresh", limit=6))],
)
async def refresh_briefing(
    actor: CurrentActor, session: DbSession, fiscal_year: int | None = None
) -> dict[str, Any]:
    return await RevenueIntelligenceService(session, actor).briefing(
        fiscal_year=fiscal_year, refresh=True
    )


class ScenarioBody(BaseModel):
    scenario: dict[str, Any]
    fiscal_year: int | None = None


@router.post("/scenario")
async def scenario(
    actor: CurrentActor, session: DbSession, body: ScenarioBody
) -> dict[str, Any]:
    return await RevenueIntelligenceService(session, actor).scenario(
        scenario=body.scenario, fiscal_year=body.fiscal_year
    )
