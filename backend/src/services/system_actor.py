
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.logging import get_logger
from src.models.organization import ORG_STATUSES_ADMITTING_USERS, Organization
from src.models.user import User, UserRole
from src.services.base import ActorContext

log = get_logger(__name__)

_SYSTEM_ROLE_PREFERENCE = (
    UserRole.DELIVERY_PMO_SYSTEM,
    UserRole.ORG_ADMIN,
    UserRole.SUPER_ADMIN,
)


async def active_org_ids(session: AsyncSession) -> list[uuid.UUID]:
    stmt = select(Organization.id).where(
        Organization.status.in_(sorted(ORG_STATUSES_ADMITTING_USERS)),
        Organization.is_platform.is_(False),
    )
    from src.db.division_scope import session_division

    division = session_division(session)
    if division is not None:
        stmt = stmt.where(Organization.enabled_divisions.contains([division]))
    return list((await session.execute(stmt)).scalars().all())


async def suspended_org_count(session: AsyncSession) -> int:
    stmt = select(Organization.id).where(
        Organization.status.notin_(sorted(ORG_STATUSES_ADMITTING_USERS))
    )
    return len(list((await session.execute(stmt)).scalars().all()))


async def system_actor_for_org(
    session: AsyncSession, org_id: uuid.UUID
) -> ActorContext | None:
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
