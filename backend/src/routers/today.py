
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.services.today_kpis_service import TodayKpisService
from src.services.today_layout_service import TodayLayoutService
from src.services.today_service import TodayService

router = APIRouter(prefix="/api/v1/today", tags=["today"])


class DismissRequest(BaseModel):
    fingerprint: str = Field(..., min_length=1, max_length=120)
    reason: str = Field(..., min_length=1, max_length=40)
    snooze_hours: int | None = Field(default=None, ge=1, le=336)


class LayoutWidget(BaseModel):
    key: str = Field(..., min_length=1, max_length=64)
    visible: bool = True
    span: str | None = None


class LayoutRequest(BaseModel):
    widgets: list[LayoutWidget] = Field(default_factory=list, max_length=50)


@router.get("")
async def today_queue(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return await TodayService(session, actor).queue()


@router.get("/kpis")
async def today_kpis(
    actor: CurrentActor,
    session: DbSession,
    period: Literal["week", "month", "quarter", "year", "custom"] = Query("quarter"),
    start: date | None = Query(None),
    end: date | None = Query(None),
) -> dict[str, Any]:
    return await TodayKpisService(session, actor).kpis(period=period, start=start, end=end)


@router.get("/layout")
async def get_layout(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return await TodayLayoutService(session, actor).get_mine()


@router.put("/layout")
async def save_layout(
    actor: CurrentActor, session: DbSession, body: LayoutRequest
) -> dict[str, Any]:
    return await TodayLayoutService(session, actor).save_mine(
        [w.model_dump() for w in body.widgets]
    )


@router.post("/dismiss")
async def dismiss_item(
    actor: CurrentActor, session: DbSession, body: DismissRequest
) -> dict[str, Any]:
    result = await TodayService(session, actor).dismiss(
        fingerprint=body.fingerprint,
        reason=body.reason,
        snooze_hours=body.snooze_hours,
    )
    result["snoozed_until"] = (
        result["snoozed_until"].isoformat() if result.get("snoozed_until") else None
    )
    return result
