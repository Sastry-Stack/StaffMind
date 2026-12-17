
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import PermissionDenied
from src.services.adoption_telemetry_service import AdoptionTelemetryService

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])


class TelemetryEvent(BaseModel):
    event_type: str = Field(..., min_length=1, max_length=100)
    occurred_at: datetime | None = None
    metadata: dict[str, Any] | None = None


class TelemetryBatch(BaseModel):
    events: list[TelemetryEvent] = Field(default_factory=list, max_length=200)


class TelemetryIngestResponse(BaseModel):
    accepted: int
    dropped: int


class AdoptionSummaryResponse(BaseModel):
    as_of: str
    dau: int
    wau: int
    mau: int
    total_active_users: int
    dau_ratio: float
    wau_ratio: float
    mau_ratio: float


_ADMIN_ROLES: frozenset[str] = frozenset(
    {"admin", "org_admin", "super_admin", "exec", "sales_ops"}
)


@router.post(
    "/event",
    response_model=TelemetryIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ingest_events(
    actor: CurrentActor,
    session: DbSession,
    body: TelemetryBatch,
) -> TelemetryIngestResponse:
    svc = AdoptionTelemetryService(session, actor)
    accepted = 0
    dropped = 0
    for ev in body.events:
        try:
            await svc.record(
                user_id=actor.user_id,
                event_type=ev.event_type,
                metadata=ev.metadata,
                occurred_at=ev.occurred_at,
            )
            accepted += 1
        except Exception:
            dropped += 1
    return TelemetryIngestResponse(accepted=accepted, dropped=dropped)


@router.get(
    "/adoption-summary",
    response_model=AdoptionSummaryResponse,
)
async def adoption_summary(
    actor: CurrentActor,
    session: DbSession,
) -> AdoptionSummaryResponse:
    if actor.role not in _ADMIN_ROLES:
        raise PermissionDenied(
            "Adoption summary is restricted to admin roles.",
            details={"role": actor.role},
        )
    svc = AdoptionTelemetryService(session, actor)
    data = await svc.summary()
    return AdoptionSummaryResponse(**data)
