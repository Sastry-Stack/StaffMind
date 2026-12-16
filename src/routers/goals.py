"""Goal routes. Spec: §04.6."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from src.core.deps import CurrentActor, DbSession
from src.schemas.common import PaginatedResponse
from src.schemas.goal import (
    GoalCreate,
    GoalResponse,
    GoalRollupResponse,
    GoalStatusRequest,
    GoalUpdate,
)
from src.services.goal_service import GoalService

router = APIRouter(prefix="/api/v1/goals", tags=["goals"])


def _to_response(g) -> GoalResponse:  # type: ignore[no-untyped-def]
    return GoalResponse.model_validate(g, from_attributes=True)


@router.get("", response_model=PaginatedResponse[GoalResponse])
async def list_goals(
    actor: CurrentActor, session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    account_id: Annotated[uuid.UUID | None, Query()] = None,
    fiscal_year: Annotated[int | None, Query()] = None,
) -> PaginatedResponse[GoalResponse]:
    svc = GoalService(session, actor)
    items, total = await svc.list(
        account_id=account_id, fiscal_year=fiscal_year,
        limit=page_size, offset=(page - 1) * page_size,
    )
    return PaginatedResponse(items=[_to_response(g) for g in items], total=total, page=page, page_size=page_size)


@router.post("", response_model=GoalResponse, status_code=status.HTTP_201_CREATED)
async def create_goal(
    actor: CurrentActor, session: DbSession, payload: GoalCreate
) -> GoalResponse:
    svc = GoalService(session, actor)
    g = await svc.create(
        account_id=payload.account_id,
        name=payload.name,
        target_currency=payload.target_currency,
        fiscal_year=payload.fiscal_year,
        target_tcv=payload.target_tcv,
    )
    return _to_response(g)


@router.get("/{goal_id}", response_model=GoalResponse)
async def get_goal(actor: CurrentActor, session: DbSession, goal_id: uuid.UUID) -> GoalResponse:
    svc = GoalService(session, actor)
    return _to_response(await svc.get(goal_id))


@router.patch("/{goal_id}", response_model=GoalResponse)
async def update_goal(
    actor: CurrentActor, session: DbSession, goal_id: uuid.UUID, payload: GoalUpdate
) -> GoalResponse:
    svc = GoalService(session, actor)
    g = await svc.update(
        goal_id,
        name=payload.name,
        target_currency=payload.target_currency,
        fiscal_year=payload.fiscal_year,
        target_tcv=payload.target_tcv,
        clear_target_tcv=payload.clear_target_tcv,
    )
    return _to_response(g)


@router.get("/{goal_id}/rollup", response_model=GoalRollupResponse)
async def rollup(actor: CurrentActor, session: DbSession, goal_id: uuid.UUID) -> GoalRollupResponse:
    svc = GoalService(session, actor)
    r = await svc.rollup(goal_id)
    return GoalRollupResponse(**r)  # type: ignore[arg-type]


@router.post("/{goal_id}/status", response_model=GoalResponse)
async def set_status(
    actor: CurrentActor, session: DbSession, goal_id: uuid.UUID, body: GoalStatusRequest
) -> GoalResponse:
    svc = GoalService(session, actor)
    return _to_response(await svc.set_status(goal_id, body.status))
