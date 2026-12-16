"""Revenue Intelligence HTTP surface (MVP-3).

The CRO's morning briefing + what-if scenarios. Composition only; the
briefing is read-only, the scenario is a pure recompute (audited). Both
leadership-gated in the service.
"""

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
    """The briefing over the LATEST persisted revenue review (pure read)."""
    return await RevenueIntelligenceService(session, actor).briefing(fiscal_year=fiscal_year)


@router.post(
    "/briefing/refresh",
    # A refresh runs a fresh Revenue Controller review — real LLM narration and
    # a persisted row — so it is POST, not a GET side-effect, and throttled so
    # a held-down button cannot become a cost lane.
    dependencies=[Depends(rate_limit_per_actor("revenue-briefing-refresh", limit=6))],
)
async def refresh_briefing(
    actor: CurrentActor, session: DbSession, fiscal_year: int | None = None
) -> dict[str, Any]:
    """Recompute the review, then return the briefing built on it.

    The GET reuses the last review by design (cheap, and the nightly cadence
    keeps it current). This is the on-demand door for "give me the latest now",
    which the UI had no way to ask for — a six-day-old briefing rendered beside
    live KPIs with no refresh affordance.
    """
    return await RevenueIntelligenceService(session, actor).briefing(
        fiscal_year=fiscal_year, refresh=True
    )


class ScenarioBody(BaseModel):
    # {"type": "deal_slips"|"deal_wins"|"deal_lost"|"conversion_delta", ...params}
    scenario: dict[str, Any]
    fiscal_year: int | None = None


@router.post("/scenario")
async def scenario(
    actor: CurrentActor, session: DbSession, body: ScenarioBody
) -> dict[str, Any]:
    return await RevenueIntelligenceService(session, actor).scenario(
        scenario=body.scenario, fiscal_year=body.fiscal_year
    )
