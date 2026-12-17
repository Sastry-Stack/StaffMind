
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.logging import get_logger
from src.models.org_email_domain import OrgEmailDomain
from src.models.organization import ORG_STATUSES_ADMITTING_USERS, Organization
from src.models.user import ApprovalStatus, User

log = get_logger(__name__)


def email_domain(email: str) -> str | None:
    value = (email or "").strip().lower()
    if "@" not in value:
        return None
    domain = value.rsplit("@", 1)[1].strip()
    return domain or None


async def resolve_org_by_email_domain(
    session: AsyncSession, email: str
) -> Organization | None:
    domain = email_domain(email)
    if domain is None:
        return None

    org = (
        await session.execute(
            select(Organization)
            .join(OrgEmailDomain, OrgEmailDomain.org_id == Organization.id)
            .where(func.lower(OrgEmailDomain.domain) == domain)
            .limit(1)
        )
    ).scalar_one_or_none()

    if org is None:
        log.info("tenant_resolution.domain_unclaimed", domain=domain)
        return None

    if org.status not in ORG_STATUSES_ADMITTING_USERS:
        log.info(
            "tenant_resolution.org_not_admitting",
            domain=domain, org_id=str(org.id), status=org.status,
        )
        return None
    return org


async def resolve_user_in_org(
    session: AsyncSession, *, org_id: uuid.UUID, email: str
) -> User | None:
    email_norm = (email or "").strip().lower()
    if not email_norm:
        return None
    return (
        await session.execute(
            select(User)
            .where(User.org_id == org_id)
            .where(func.lower(User.email) == email_norm)
            .where(User.is_deleted.is_(False))
            .limit(1)
        )
    ).scalar_one_or_none()


async def resolve_user_for_local_login(
    session: AsyncSession, email: str
) -> tuple[Organization, User] | tuple[None, None]:
    org = await resolve_org_by_email_domain(session, email)
    if org is None:
        return None, None
    user = await resolve_user_in_org(session, org_id=org.id, email=email)
    if user is None:
        log.info(
            "tenant_resolution.no_user_in_org",
            org_id=str(org.id), domain=email_domain(email),
        )
        return None, None
    return org, user


async def username_taken_in_org(
    session: AsyncSession, *, org_id: uuid.UUID, username: str
) -> bool:
    value = (username or "").strip().lower()
    if not value:
        return False
    found = (
        await session.execute(
            select(User.id)
            .where(User.org_id == org_id)
            .where(func.lower(User.username) == value)
            .limit(1)
        )
    ).scalar_one_or_none()
    return found is not None


def membership_is_eligible(user: User | None) -> tuple[bool, str | None]:
    from src.services.auth_service import membership_is_eligible as _impl

    return _impl(user)


__all__ = [
    "ApprovalStatus",
    "email_domain",
    "membership_is_eligible",
    "resolve_org_by_email_domain",
    "resolve_user_for_local_login",
    "resolve_user_in_org",
    "username_taken_in_org",
]
