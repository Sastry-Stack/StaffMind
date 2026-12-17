
from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy import select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import PermissionDenied
from src.core.logging import get_logger
from src.models.organization import Organization
from src.services.base import ActorContext, humanize_role

log = get_logger(__name__)

PLATFORM_CAPABLE_ROLES: frozenset[str] = frozenset({"platform_admin"})


async def require_platform_admin(
    actor: CurrentActor, session: DbSession
) -> ActorContext:
    if actor.role not in PLATFORM_CAPABLE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted for this action.",
            details={"required": sorted(PLATFORM_CAPABLE_ROLES)},
        )

    is_platform = (
        await session.execute(
            select(Organization.is_platform).where(Organization.id == actor.org_id)
        )
    ).scalar_one_or_none()

    if not is_platform:
        log.warning(
            "platform.access_refused",
            org_id=str(actor.org_id),
            user_id=str(actor.user_id),
            role=actor.role,
        )
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted for this action.",
            details={"required": sorted(PLATFORM_CAPABLE_ROLES)},
        )

    return actor


PlatformActor = Annotated[ActorContext, Depends(require_platform_admin)]
