"""The ONE place a signal becomes an organization.

RES-07 asks for a single resolution implementation. Before this module there
were four, and they disagreed:

  * SSO             → the literal string `"pinacca"`          (auth_service.py)
  * local login     → first row matching the email, ANY org  (auth.py)
  * registration    → the first organization ever created    (auth.py)
  * forgot-password → same global lookup as local login      (auth.py)

Three of those are findings in their own right (C-2, C-3, C-4). What they share
is that each was written when one organization existed, where every one of them
gives the same answer. With two, they give four different answers and three are
wrong.

THE PRECEDENCE, WHICH THIS DOCSTRING IS (RES-02)
------------------------------------------------
1. **A verified identity-provider directory id** — the strongest signal, and
   the only one usable for federation. Lands in Phase 8; the hook is here so
   there is one place for it to land rather than a fifth implementation.
2. **A verified email domain** → `org_email_domains`. This resolves LOCAL
   logins, where the address is the only signal there is.
3. **Nothing else.** No "first org", no "only org", no fallback.

WHY FAILURE IS SILENT TO THE CALLER (IAM-14)
--------------------------------------------
Every refusal below returns None and lets the caller produce one generic
message. "This directory isn't onboarded", "no organization owns that domain"
and "that account is disabled" are three different facts, and telling them
apart hands an unauthenticated caller a way to enumerate which companies are
customers and in what state. The reason goes to the log, never to the response.
"""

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
    """The domain part of an address, normalised. None when it isn't one."""
    value = (email or "").strip().lower()
    if "@" not in value:
        return None
    domain = value.rsplit("@", 1)[1].strip()
    return domain or None


async def resolve_org_by_email_domain(
    session: AsyncSession, email: str
) -> Organization | None:
    """The organization that owns this address's domain, or None.

    None covers every failure — unparseable address, unclaimed domain, and an
    organization that exists but may not admit users. The caller cannot tell
    which, deliberately.
    """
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

    # A suspended or archived tenant resolves to nothing. Returning the org and
    # letting a later gate catch it would work, but it would also mean every
    # caller had to remember that gate — and the one that forgets produces a
    # login into a suspended tenant.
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
    """Find a user BY EMAIL WITHIN ONE ORG.

    The predicate is the point. The previous lookup was global and resolved
    ambiguity with `ORDER BY is_active DESC, created_at DESC LIMIT 1` — so one
    address in two organizations signed in to whichever row sorted first
    (finding C-2). An address may legitimately exist in two tenants; which one
    you reach is decided by the ORG, never by a sort order.
    """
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
    """Domain → organization → user, in that order.

    Returns (None, None) for every failure. The caller emits one message for
    all of them.
    """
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
    """Is this username already used INSIDE this organization?

    `users.username` is documented as per-org unique, but the registration
    check queried it globally and answered "That username is taken" — telling a
    stranger that somebody, somewhere, in some other company, had picked it
    (finding M-10, IAM-14). The query now matches the schema it is guarding.
    """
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
    """May this principal hold a session? Re-exported from auth_service.

    Lives there because that module owns token issuance; named here because
    this is where callers look for "is this person allowed in". One
    implementation, two doorways.
    """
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
