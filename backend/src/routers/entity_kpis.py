
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Query

from src.core.deps import CurrentActor, DbSession
from src.services.entity_kpis_service import EntityKpisService

router = APIRouter(prefix="/api/v1/kpis", tags=["entity-kpis"])

Period = Literal["week", "month", "quarter", "year", "custom"]


@router.get("/accounts")
async def account_kpis(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return await EntityKpisService(session, actor).accounts()


@router.get("/opportunities")
async def opportunity_kpis(
    actor: CurrentActor, session: DbSession, period: Period = Query("quarter"),
    start: date | None = Query(None), end: date | None = Query(None),
) -> dict[str, Any]:
    return await EntityKpisService(session, actor).opportunities(
        period=period, start=start, end=end
    )


@router.get("/leads")
async def lead_kpis(
    actor: CurrentActor, session: DbSession, period: Period = Query("quarter"),
    start: date | None = Query(None), end: date | None = Query(None),
) -> dict[str, Any]:
    return await EntityKpisService(session, actor).leads(
        period=period, start=start, end=end
    )
