"""The fleet's one way to enumerate tenants and act inside one.

WHY THIS MODULE EXISTS
----------------------
`select(Organization.id)` appeared **fourteen times** in `src/jobs/tasks.py`,
and `_system_actor` existed twice — once there and once in
`src/routers/webhooks.py`. Every one of those fourteen would have needed the
same edit to honour a tenant's status, and the fifteenth added next year would
have been written by copying one of the others (rule 12). Consolidating them is
the point: "skip suspended orgs" becomes one line in one place instead of a
convention fourteen sites are expected to remember.

TWO FAILURES THIS CLOSES
------------------------
**1. Silent skips.** The old resolver returned `None` when an org had no active
admin, and every caller did a bare `continue`. Nothing was logged, counted or
audited. A newly provisioned tenant whose administrator has not completed their
first sign-in therefore gets no notification dispatch, no stale-lead scan, no
revenue snapshot and no autonomous-ops review — and nobody finds out until
somebody asks why their forecast has no baseline. Absence must be visible
(006 §10, no silent failures).

The two reasons are counted apart, which matters more than it looks:

    orgs_skipped_suspended   expected — we deliberately paused this tenant
    orgs_skipped_no_actor    a fault  — this tenant is broken

Collapsing them into one number is how "we suspended them on purpose" and
"their jobs have been dead for a week" come to look identical on a dashboard.

**2. Borrowed identity.** The old actor took a human administrator's `user_id`
and `region_id` and stamped the system role on top, so every nightly audit row
was attributed to a person who did not act. A per-org `delivery_pmo_system`
principal is created at provisioning time for exactly this; the human admin
remains only as a fallback for orgs provisioned before that existed.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.logging import get_logger
from src.models.organization import ORG_STATUSES_ADMITTING_USERS, Organization
from src.models.user import User, UserRole
from src.services.base import ActorContext

log = get_logger(__name__)

#: Preference order for the principal a background job acts as. The dedicated
#: system user first; a human administrator only as a compatibility fallback.
_SYSTEM_ROLE_PREFERENCE = (
    UserRole.DELIVERY_PMO_SYSTEM,
    UserRole.ORG_ADMIN,
    UserRole.SUPER_ADMIN,
)


async def active_org_ids(session: AsyncSession) -> list[uuid.UUID]:
    """Every org a background job may act on.

    Suspended and archived tenants are excluded here, once, rather than in
    fourteen loops. `provisioning` is excluded too: a half-seeded tenant must
    not be swept by the nightly fleet before it is finished.

    THE PLATFORM ORG IS EXCLUDED, AND IT IS NOT A MISSING-PRINCIPAL PROBLEM
    ----------------------------------------------------------------------
    The vendor's own org (`is_platform`) holds no business data by design — no
    contacts, no opportunities, no notifications — so every fleet loop found
    nothing to do in it. Worse, it can never have a system actor: its only
    users are `platform_admin`, which is deliberately NOT `super_admin` so a
    customer cannot promote their way into the control plane (IAM-04), and
    `system_actor_for_org` looks for delivery_pmo_system / org_admin /
    super_admin.

    So `report_missing_actor` fired for it on EVERY pass of all fifteen loops.
    In dev that was an ERROR line and an audit row every thirty seconds —
    roughly 2,880 rows a day, forever, describing a condition that is correct
    and cannot be repaired. That is not a warning anyone can act on; it is the
    noise the next real worker error would have been lost in.

    Excluded here rather than taught to each loop, for the same reason
    suspension is: this is the one place that decides which tenants the fleet
    sweeps.
    """
    stmt = select(Organization.id).where(
        Organization.status.in_(sorted(ORG_STATUSES_ADMITTING_USERS)),
        Organization.is_platform.is_(False),
    )
    # A job whose session is pinned to a division (the Services fleet, via
    # `services_session`) works only for orgs that HAVE that StaffMind (migration
    # 0112) — an org without Services gets no Services forecast, snapshot or
    # stale-deal nag. An unpinned session (notifications, digests) serves
    # every org, whatever it has.
    from src.db.division_scope import session_division

    division = session_division(session)
    if division is not None:
        stmt = stmt.where(Organization.enabled_divisions.contains([division]))
    return list((await session.execute(stmt)).scalars().all())


async def suspended_org_count(session: AsyncSession) -> int:
    """How many orgs were deliberately left out of this cycle.

    Reported alongside the work totals so a deliberate pause never reads as a
    fault, and a fault never hides behind a pause.
    """
    stmt = select(Organization.id).where(
        Organization.status.notin_(sorted(ORG_STATUSES_ADMITTING_USERS))
    )
    return len(list((await session.execute(stmt)).scalars().all()))


async def system_actor_for_org(
    session: AsyncSession, org_id: uuid.UUID
) -> ActorContext | None:
    """The principal a background job acts as inside one org.

    Returns None only when the org has no usable principal at all — which is a
    fault, and which the caller must COUNT and LOG rather than `continue` past.
    """
    for role in _SYSTEM_ROLE_PREFERENCE:
        principal = (
            await session.execute(
                select(User)
                .where(User.org_id == org_id)
                .where(User.is_active.is_(True))
                .where(User.role == role)
                .limit(1)
            )
        ).scalar_one_or_none()
        if principal is not None:
            return ActorContext(
                org_id=org_id,
                user_id=principal.id,
                role=UserRole.DELIVERY_PMO_SYSTEM.value,
                region_id=principal.region_id,
                is_restricted_partner=False,
            )
    return None


async def report_missing_actor(org_id: uuid.UUID, task_name: str) -> None:
    """Make a skipped org loud: log it, and audit it against the org.

    The audit row is the part that matters. A log line is seen by whoever is
    reading logs that day; an audit row against the tenant is still there next
    month when somebody asks why this customer has no snapshots.

    It opens its OWN session and commits, deliberately. Callers discover a
    missing actor and then `continue`, skipping their own commit — so a row
    added to the caller's session would be rolled away by the very control
    flow that makes this function necessary. Self-contained is the only shape
    that survives the caller doing the normal thing.
    """
    from src.db.session import get_session_factory
    from src.models.audit_log import AuditLog

    async with get_session_factory()() as session:
        slug = (
            await session.execute(
                select(Organization.slug).where(Organization.id == org_id)
            )
        ).scalar_one_or_none()
        log.error(
            "jobs.system_actor_missing",
            org_id=str(org_id),
            org_slug=slug,
            task=task_name,
        )
        session.add(
            AuditLog(
                org_id=org_id,
                user_id=None,
                action="jobs.system_actor_missing",
                entity_type="organizations",
                entity_id=org_id,
                context={
                    "task": task_name,
                    "detail": (
                        "No active delivery_pmo_system, org_admin or super_admin "
                        "exists for this organization, so the task could not run "
                        "for it. Background work is silently absent until a "
                        "principal exists."
                    ),
                },
            )
        )
        await session.commit()
