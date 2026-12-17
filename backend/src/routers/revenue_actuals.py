
from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, status

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import PermissionDenied
from src.schemas.revenue_actual import (
    RevenueActualCreate,
    RevenueActualList,
    RevenueActualRead,
)
from src.services.base import LEADERSHIP_ROLES
from src.services.revenue_actuals_service import RevenueActualsService

router = APIRouter(prefix="/api/v1/revenue-actuals", tags=["revenue-actuals"])

_READ_ROLES: frozenset[str] = LEADERSHIP_ROLES | {"sales_manager"}


@router.post("", response_model=RevenueActualRead, status_code=status.HTTP_201_CREATED)
async def record_actual(
    actor: CurrentActor, session: DbSession, body: RevenueActualCreate
) -> RevenueActualRead:
    svc = RevenueActualsService(session, actor)
    row = await svc.record_manual(
        opportunity_id=body.opportunity_id,
        amount=body.amount,
        currency=body.currency,
        recognized_at=body.recognized_at,
        note=body.note,
        source_reference=body.source_reference,
    )
    return RevenueActualRead.model_validate(row)


@router.get("", response_model=RevenueActualList)
async def list_actuals(
    actor: CurrentActor,
    session: DbSession,
    fiscal_year: int | None = Query(default=None),
    opportunity_id: uuid.UUID | None = Query(default=None),
) -> RevenueActualList:
    if actor.role not in _READ_ROLES:
        raise PermissionDenied(
            "Viewing revenue actuals is leadership-only.",
            details={"actor_role": actor.role},
        )
    svc = RevenueActualsService(session, actor)
    rows = await svc.list(fiscal_year=fiscal_year, opportunity_id=opportunity_id)
    return RevenueActualList(
        items=[RevenueActualRead.model_validate(r) for r in rows], total=len(rows)
    )
