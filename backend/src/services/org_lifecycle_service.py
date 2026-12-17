
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import tenant_state
from src.core.exceptions import NotFound, Validation
from src.core.logging import get_logger
from src.models.audit_log import AuditLog
from src.models.organization import ORG_STATUSES, Organization

log = get_logger(__name__)

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "provisioning": {"active", "archived"},
    "active": {"suspended", "archived"},
    "suspended": {"active", "archived"},
    "archived": {"active"},
}


async def _load(session: AsyncSession, org_id: uuid.UUID) -> Organization:
    org = (
        await session.execute(select(Organization).where(Organization.id == org_id))
    ).scalar_one_or_none()
    if org is None:
        raise NotFound("Organization not found.")
    return org


async def set_status(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    new_status: str,
    reason: str,
    actor_user_id: uuid.UUID | None,
    actor_org_id: uuid.UUID | None = None,
) -> Organization:
    if new_status not in ORG_STATUSES:
        raise Validation(
            f"Unknown status {new_status!r}.",
            details={"allowed": sorted(ORG_STATUSES)},
        )
    if not (reason or "").strip():
        raise Validation(
            "A reason is required. A tenant that was locked out with no "
            "recorded reason cannot be explained to the customer later."
        )

    org = await _load(session, org_id)
    previous = org.status
    if previous == new_status:
        return org

    allowed = ALLOWED_TRANSITIONS.get(previous, set())
    if new_status not in allowed:
        raise Validation(
            f"Cannot move an organization from {previous!r} to {new_status!r}.",
            details={"allowed_from_here": sorted(allowed)},
        )

    org.status = new_status
    org.status_reason = reason.strip()
    org.status_changed_at = datetime.now(UTC)
    org.status_changed_by = actor_user_id

    session.add(
        AuditLog(
            org_id=org.id,
            user_id=actor_user_id,
            action=f"org.{new_status}",
            entity_type="organizations",
            entity_id=org.id,
            context={
                "slug": org.slug,
                "previous_status": previous,
                "new_status": new_status,
                "reason": reason.strip(),
                "actor_org_id": str(actor_org_id) if actor_org_id else None,
            },
        )
    )
    await session.flush()

    if org.admits_users:
        await tenant_state.clear_org_state(org.id)
    else:
        await tenant_state.set_org_state(org.id, new_status)

    log.info(
        "org.lifecycle_transition",
        org_id=str(org.id),
        slug=org.slug,
        previous=previous,
        new=new_status,
        actor_user_id=str(actor_user_id) if actor_user_id else None,
    )
    return org


async def suspend(session: AsyncSession, *, org_id: uuid.UUID, reason: str,
                  actor_user_id: uuid.UUID | None,
                  actor_org_id: uuid.UUID | None = None) -> Organization:
    return await set_status(
        session, org_id=org_id, new_status="suspended", reason=reason,
        actor_user_id=actor_user_id, actor_org_id=actor_org_id,
    )


async def reinstate(session: AsyncSession, *, org_id: uuid.UUID, reason: str,
                    actor_user_id: uuid.UUID | None,
                    actor_org_id: uuid.UUID | None = None) -> Organization:
    return await set_status(
        session, org_id=org_id, new_status="active", reason=reason,
        actor_user_id=actor_user_id, actor_org_id=actor_org_id,
    )


async def archive(session: AsyncSession, *, org_id: uuid.UUID, reason: str,
                  actor_user_id: uuid.UUID | None,
                  actor_org_id: uuid.UUID | None = None) -> Organization:
    return await set_status(
        session, org_id=org_id, new_status="archived", reason=reason,
        actor_user_id=actor_user_id, actor_org_id=actor_org_id,
    )
