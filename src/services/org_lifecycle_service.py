"""Tenant lifecycle transitions — suspend, reinstate, archive.

Every transition does three things, and all three matter:

  1. moves `organizations.status`,
  2. publishes the new state to `core/tenant_state`, so it takes effect on
     every running instance within the documented bound rather than when the
     next access token happens to expire, and
  3. writes an audit row naming the actor, the reason and the previous state
     (LIF-13).

Dropping any one of them produces a different bug. Without (2), suspension is
advisory for 15 minutes on every instance. Without (3), "why was this customer
locked out on the 14th" has no answer. Without (1), it un-suspends on the next
deploy when Redis is flushed — which is the most dangerous of the three,
because the tenant looks suspended right up until it silently isn't.

WHY THIS IS NOT A `TenantScopedService`
---------------------------------------
Every other service in this codebase scopes to the actor's own org. These
operations act on a DIFFERENT org from the caller's by definition — it is the
platform operating on a tenant, not a tenant operating on itself. That makes
them system-scoped (ADM-01, ADM-07), and the authorization that guards them is
platform authority, not a tenant role. The gate lives at the route layer, which
is where the platform/tenant boundary is drawn; this module refuses to invent a
second one.
"""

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

#: Transitions a platform admin may make, and what each is FOR.
#:
#: `provisioning` is absent as a destination on purpose: it is a birth state
#: owned by the provisioner, not somewhere an operator sends a live tenant. A
#: tenant that needs re-seeding is suspended and re-provisioned, which leaves
#: an audit trail; moving it back to `provisioning` would look like it had
#: never been live.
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
    """Move a tenant's lifecycle state. The only way to do so.

    `reason` is required, not optional. A suspension without a reason is a
    support ticket six months later that nobody can answer, and ADM-07 wants
    lifecycle operations attributable.
    """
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
            # The SUBJECT org, so the trail lives with the tenant it concerns.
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
                # The acting org, recorded because without it a platform
                # action on a customer is indistinguishable from that customer
                # doing it to themselves (OBS-03, target vs actor tenant).
                "actor_org_id": str(actor_org_id) if actor_org_id else None,
            },
        )
    )
    await session.flush()

    # Publish AFTER the row moves. If the process dies between the two, the
    # database is authoritative and the next state read repairs the cache —
    # whereas publishing first would leave a tenant locked out with no record
    # of why, and nothing to reconcile against.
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
