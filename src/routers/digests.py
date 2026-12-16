"""FR-R-17 — Scheduled email digest routes.

Endpoints:
  GET    /api/v1/digests/subscriptions       — list mine
  POST   /api/v1/digests/subscriptions       — upsert mine
  DELETE /api/v1/digests/subscriptions/{id}  — cancel mine
  POST   /api/v1/digests/send-now            — render + dispatch immediately
                                                (for verification / test runs)
"""

from __future__ import annotations

import uuid
from datetime import UTC
from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.services.digest_service import DigestService

router = APIRouter(prefix="/api/v1/digests", tags=["digests"])


class SubscriptionUpsertRequest(BaseModel):
    digest_type: str = Field(default="sales_leader_weekly")
    day_of_week: int | None = Field(default=0, ge=0, le=6)
    local_hour: int = Field(default=8, ge=0, le=23)
    user_timezone: str = Field(default="UTC")
    is_active: bool = True


class SubscriptionResponse(BaseModel):
    id: str
    user_id: str
    digest_type: str
    day_of_week: int | None
    local_hour: int
    user_timezone: str
    is_active: bool
    last_sent_at: str | None


class SendNowRequest(BaseModel):
    digest_type: str = "sales_leader_weekly"
    to_email: str | None = None  # admin override; defaults to current user


def _to_sub_response(s: Any) -> SubscriptionResponse:
    return SubscriptionResponse(
        id=str(s.id),
        user_id=str(s.user_id),
        digest_type=s.digest_type,
        day_of_week=s.day_of_week,
        local_hour=s.local_hour,
        user_timezone=s.user_timezone,
        is_active=s.is_active,
        last_sent_at=s.last_sent_at.isoformat() if s.last_sent_at else None,
    )


@router.get("/subscriptions", response_model=list[SubscriptionResponse])
async def list_my_subscriptions(
    actor: CurrentActor, session: DbSession,
) -> list[SubscriptionResponse]:
    svc = DigestService(session, actor)
    rows = await svc.list_my_subscriptions()
    return [_to_sub_response(r) for r in rows]


@router.post(
    "/subscriptions",
    response_model=SubscriptionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upsert_subscription(
    actor: CurrentActor, session: DbSession, body: SubscriptionUpsertRequest,
) -> SubscriptionResponse:
    svc = DigestService(session, actor)
    sub = await svc.upsert_subscription(
        digest_type=body.digest_type,
        day_of_week=body.day_of_week,
        local_hour=body.local_hour,
        user_timezone=body.user_timezone,
        is_active=body.is_active,
    )
    return _to_sub_response(sub)


@router.delete("/subscriptions/{sub_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def unsubscribe(
    actor: CurrentActor, session: DbSession, sub_id: uuid.UUID,
) -> None:
    svc = DigestService(session, actor)
    await svc.unsubscribe(sub_id)


@router.post("/send-now")
async def send_now(
    actor: CurrentActor, session: DbSession, body: SendNowRequest,
) -> dict[str, Any]:
    svc = DigestService(session, actor)
    return await svc.send_now(digest_type=body.digest_type, to_email=body.to_email)


# ── Admin endpoints (sales_manager+ only) ────────────────────────────────

class BulkSubscribeRequest(BaseModel):
    target_user_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=200)
    digest_type: str = Field(default="sales_leader_weekly")
    day_of_week: int | None = Field(default=0, ge=0, le=6)
    local_hour: int = Field(default=8, ge=0, le=23)
    user_timezone: str = Field(default="UTC")


@router.post("/subscriptions/bulk")
async def bulk_subscribe(
    actor: CurrentActor, session: DbSession, body: BulkSubscribeRequest,
) -> dict[str, int]:
    """FR-R-17 admin extension — sales_manager+ can subscribe multiple
    users at once (e.g., sign up the whole team for the Monday digest)."""
    svc = DigestService(session, actor)
    return await svc.bulk_subscribe(
        target_user_ids=body.target_user_ids,
        digest_type=body.digest_type,
        day_of_week=body.day_of_week,
        local_hour=body.local_hour,
        user_timezone=body.user_timezone,
    )


@router.get("/subscriptions/org", response_model=list[SubscriptionResponse])
async def list_org_subscriptions(
    actor: CurrentActor, session: DbSession,
    digest_type: str | None = None,
) -> list[SubscriptionResponse]:
    """Admin view — every subscription in the org. Role-gated server-side."""
    svc = DigestService(session, actor)
    rows = await svc.list_org_subscriptions(digest_type=digest_type)
    return [_to_sub_response(r) for r in rows]


@router.post("/dispatch-now")
async def dispatch_now(
    actor: CurrentActor, session: DbSession,
) -> dict[str, int]:
    """FR-R-17 admin verify — force the digest scheduler to run immediately
    instead of waiting for the hourly beat tick. Walks every active
    subscription across this org and sends those whose local-time window
    matches `now` (same logic the beat task uses).

    Role-gated to sales_manager+ via the same helper as bulk subscribe;
    a malformed click here can't fan out emails outside the actor's org
    because `dispatch_due_subscriptions` already filters by tenancy.
    """
    from datetime import datetime

    from src.core.exceptions import PermissionDenied
    from src.services.base import humanize_role
    if actor.role not in ("sales_manager", "exec", "org_admin", "super_admin"):
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to force-dispatch digests.",
        )
    counts = await DigestService.dispatch_due_subscriptions(
        session, now_utc=datetime.now(UTC), org_id=actor.org_id,
    )
    return counts
