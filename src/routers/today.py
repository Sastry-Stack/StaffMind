"""Today HTTP surface (MISSION-005) — the seller's front door.

Read + dismiss only: every actionable item links into its owning surface
(approvals, deals, tasks, the bell); nothing here mutates business data.
"""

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
    #: The width the user put this block at. Free-form here and CORRECTED in
    #: `TodayLayoutService._span` against the block's own catalog entry, which
    #: is the only place that knows which widths a block reads well at — an
    #: enum here would have to be kept in step with it and would refuse where
    #: the service self-heals.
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
    """Role-driven KPI strip for Today. Leadership → org scope; rep → own scope;
    other roles → empty (honest). Target-relative tiles carry a % only for
    quarter/year; week/month/custom-range show booked-in-window flow."""
    return await TodayKpisService(session, actor).kpis(period=period, start=start, end=end)


@router.get("/layout")
async def get_layout(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    """The user's personalized Today board (widgets + order + visibility +
    width) plus the catalog their role is offered. Reconciled against the
    catalog on every read.

    WHICH board depends on the caller's DIVISION — the Services cockpit rail
    or the Talent Solutions dashboard (0106). One route, one reconciler, two
    catalogs; this path is in `STAFFING_ROUTE_PREFIXES` while `/api/v1/today`
    itself is not."""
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
