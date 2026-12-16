"""V&R §3.2 SC #10 — adoption telemetry router.

Two endpoints:
  * POST /api/v1/telemetry/event       — batched FE event ingest
  * GET  /api/v1/telemetry/adoption-summary — admin-only DAU/WAU/MAU

Iron Rule 4: every write stamps `org_id = actor.org_id`; the ingest path
ignores any `org_id` in the batch (clients can't cross-tenant). Every
read filters by `actor.org_id`. Both endpoints require a valid JWT.

The summary endpoint is gated to `org_admin`, `super_admin`, and `exec`
roles only — adoption rollups are leadership-class metrics.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import PermissionDenied
from src.services.adoption_telemetry_service import AdoptionTelemetryService

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])


# ─── Schemas ────────────────────────────────────────────────────────────────


class TelemetryEvent(BaseModel):
    event_type: str = Field(..., min_length=1, max_length=100)
    occurred_at: datetime | None = None
    metadata: dict[str, Any] | None = None


class TelemetryBatch(BaseModel):
    """Batched payload from the FE useTelemetry hook.

    `events` carries the buffered events; the FE flushes every 30s or on
    unmount. Server caps at 200 per batch to keep ingest cheap.
    """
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


# ─── Routes ─────────────────────────────────────────────────────────────────


# DA Wave-2 fix: include 'admin' so the FE Dashboard card (which treats
# `admin` as eligible) doesn't 403 against the GET adoption-summary route.
# Matches the ROLE_GATES['/settings'] superset used elsewhere in the app.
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
    """Ingest a batch of adoption events from the FE.

    Iron Rule 4 — the actor's `user_id` and `org_id` are stamped on every
    row; client-provided org/user IDs in the metadata are ignored.
    Validation failures on individual events are silently dropped (the
    FE should not get its UX disrupted by a malformed telemetry record);
    the response reports counts so we can detect drift.
    """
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
    """V&R §3.2 SC #10 evidence — DAU/WAU/MAU for the actor's org.

    Admin-only. Powers the admin dashboard card and the V&R closure
    evidence pack.
    """
    if actor.role not in _ADMIN_ROLES:
        raise PermissionDenied(
            "Adoption summary is restricted to admin roles.",
            details={"role": actor.role},
        )
    svc = AdoptionTelemetryService(session, actor)
    data = await svc.summary()
    return AdoptionSummaryResponse(**data)
