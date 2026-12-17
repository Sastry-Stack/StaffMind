
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import func, select

from src.core.deps import DbSession
from src.core.exceptions import Conflict, NotFound, Validation
from src.core.logging import get_logger
from src.core.platform_deps import PlatformActor
from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.models.org_email_domain import OrgEmailDomain
from src.models.organization import Organization
from src.models.user import User, UserRole
from src.schemas.platform_orgs import (
    OrgCounts,
    PlatformOrgDomain,
    PlatformOrgDomainCreate,
    PlatformOrgDomainList,
    PlatformOrgCreate,
    PlatformOrgList,
    PlatformOrgMember,
    PlatformOrgMemberList,
    PlatformOrgStatusChange,
    PlatformOrgSummary,
    PlatformOrgUpdate,
)
from src.services import org_lifecycle_service as lifecycle
from src.services.org_provisioning_service import provision_org_with_admin

log = get_logger(__name__)

router = APIRouter(prefix="/api/v1/platform/orgs", tags=["platform"])


async def _counts(session, org_id: uuid.UUID) -> OrgCounts:
    async def _n(model) -> int:
        stmt = select(func.count()).select_from(model).where(model.org_id == org_id)
        if hasattr(model, "is_deleted"):
            stmt = stmt.where(model.is_deleted.is_(False))
        return int((await session.execute(stmt)).scalar_one())

    return OrgCounts(
        users=await _n(User),
        accounts=await _n(Account),
        contacts=await _n(Contact),
        leads=await _n(Lead),
        opportunities=await _n(Opportunity),
    )


async def _summary(session, org: Organization) -> PlatformOrgSummary:
    return PlatformOrgSummary(
        id=org.id,
        name=org.name,
        slug=org.slug,
        domain=org.domain or None,
        status=org.status,
        status_reason=org.status_reason,
        status_changed_at=org.status_changed_at,
        is_platform=org.is_platform,
        sso_enforced=org.sso_enforced,
        subscription_plan=org.subscription_plan,
        ai_budget_usd=float(org.ai_budget_usd),
        ai_spent_usd=float(org.ai_spent_usd),
        created_at=org.created_at,
        counts=await _counts(session, org.id),
        enabled_divisions=sorted(org.enabled_divisions or []),
    )


async def _load(session, org_id: uuid.UUID) -> Organization:
    org = (
        await session.execute(select(Organization).where(Organization.id == org_id))
    ).scalar_one_or_none()
    if org is None:
        raise NotFound("Organization not found.")
    return org


@router.get("", response_model=PlatformOrgList)
async def list_orgs(
    actor: PlatformActor,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
    include_archived: Annotated[bool, Query()] = False,
) -> PlatformOrgList:
    stmt = select(Organization)
    if not include_archived:
        stmt = stmt.where(Organization.status != "archived")

    total = int(
        (
            await session.execute(
                select(func.count()).select_from(stmt.subquery())
            )
        ).scalar_one()
    )
    rows = (
        await session.execute(
            stmt.order_by(Organization.created_at.desc()).limit(limit).offset(offset)
        )
    ).scalars().all()

    return PlatformOrgList(
        items=[await _summary(session, o) for o in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{org_id}", response_model=PlatformOrgSummary)
async def get_org(
    actor: PlatformActor, session: DbSession, org_id: uuid.UUID
) -> PlatformOrgSummary:
    return await _summary(session, await _load(session, org_id))


@router.get("/{org_id}/members", response_model=PlatformOrgMemberList)
async def list_org_members(
    actor: PlatformActor,
    session: DbSession,
    org_id: uuid.UUID,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PlatformOrgMemberList:
    await _load(session, org_id)

    base = select(User).where(User.org_id == org_id).where(User.is_deleted.is_(False))
    total = int(
        (await session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    )
    rows = (
        await session.execute(
            base.order_by(User.created_at.asc()).limit(limit).offset(offset)
        )
    ).scalars().all()

    return PlatformOrgMemberList(
        items=[
            PlatformOrgMember(
                id=u.id,
                email=u.email,
                first_name=u.first_name,
                last_name=u.last_name,
                role=u.role.value if hasattr(u.role, "value") else str(u.role),
                is_active=u.is_active,
                is_locked=u.is_locked,
                approval_status=u.approval_status,
                last_login_at=getattr(u, "last_login_at", None),
                created_at=u.created_at,
            )
            for u in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=PlatformOrgSummary, status_code=status.HTTP_201_CREATED)
async def create_org(
    actor: PlatformActor, session: DbSession, body: PlatformOrgCreate
) -> PlatformOrgSummary:
    try:
        report = await provision_org_with_admin(
            session,
            org_slug=body.slug,
            org_name=body.name,
            org_domain=body.domain,
            admin_email=body.admin_email,
            admin_first_name=body.admin_first_name,
            admin_last_name=body.admin_last_name,
            admin_region_code=body.admin_region_code,
        )
    except ValueError as exc:
        raise Validation(str(exc)) from exc

    org = await _load(session, uuid.UUID(str(report["org_id"])))
    log.info(
        "platform.org_provisioned",
        org_id=str(org.id),
        slug=org.slug,
        created=report.get("org_created"),
        actor_user_id=str(actor.user_id),
        actor_org_id=str(actor.org_id),
    )
    return await _summary(session, org)


@router.patch("/{org_id}", response_model=PlatformOrgSummary)
async def update_org(
    actor: PlatformActor, session: DbSession, org_id: uuid.UUID, body: PlatformOrgUpdate
) -> PlatformOrgSummary:
    org = await _load(session, org_id)

    if body.name is not None:
        org.name = body.name
    if body.subscription_plan is not None:
        org.subscription_plan = body.subscription_plan
    if body.ai_budget_usd is not None:
        org.ai_budget_usd = body.ai_budget_usd
    if body.sso_enforced is not None:
        org.sso_enforced = body.sso_enforced
    if body.enabled_divisions is not None:
        await _set_enabled_divisions(session, actor, org, body.enabled_divisions)

    await session.flush()
    log.info(
        "platform.org_updated",
        org_id=str(org.id),
        actor_user_id=str(actor.user_id),
        fields=sorted(body.model_dump(exclude_none=True).keys()),
    )
    return await _summary(session, org)


async def _set_enabled_divisions(session, actor, org: Organization, wanted: list[str]) -> None:
    from src.core import tenant_state
    from src.core.division import DIVISION_LABELS, DIVISION_SWITCH_ROLES, DIVISIONS

    unknown = sorted(set(wanted) - DIVISIONS)
    if unknown:
        raise Validation(f"Unknown StaffMind: {', '.join(unknown)}. Use services and/or staffing.")
    new = sorted(set(wanted))
    if not new:
        raise Validation("An organisation needs at least one StaffMind turned on.")
    previous = sorted(org.enabled_divisions or [])
    if new == previous:
        return

    for division in sorted(set(previous) - set(new)):
        stranded = (
            await session.execute(
                select(func.count(User.id))
                .where(User.org_id == org.id)
                .where(User.division == division)
                .where(User.is_active.is_(True))
                .where(User.is_deleted.is_(False))
                .where(User.role.notin_([UserRole(r) for r in sorted(DIVISION_SWITCH_ROLES)]))
            )
        ).scalar_one()
        if stranded:
            label = DIVISION_LABELS[division]
            raise Conflict(
                f"{stranded} {'person still works' if stranded == 1 else 'people still work'} "
                f"in the {label} StaffMind. Move them to the other StaffMind or deactivate them "
                f"before turning {label} off.",
                details={"division": division, "users": stranded, "code": "division_in_use"},
            )

    org.enabled_divisions = new
    session.add(
        AuditLog(
            org_id=org.id,
            user_id=actor.user_id,
            action="org.divisions_changed",
            entity_type="organizations",
            entity_id=org.id,
            context={
                "slug": org.slug,
                "previous": previous,
                "new": new,
                "actor_org_id": str(actor.org_id),
            },
        )
    )
    await session.flush()
    await tenant_state.set_org_divisions(org.id, new)


async def _transition(
    session, actor, org_id: uuid.UUID, new_status: str, reason: str
) -> PlatformOrgSummary:
    org = await _load(session, org_id)

    if org.is_platform and new_status != "active":
        raise Conflict(
            "The platform organization cannot be suspended or archived — doing "
            "so would lock out the only principal able to reverse it."
        )

    await lifecycle.set_status(
        session,
        org_id=org_id,
        new_status=new_status,
        reason=reason,
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
    )
    return await _summary(session, org)


@router.post("/{org_id}/suspend", response_model=PlatformOrgSummary)
async def suspend_org(
    actor: PlatformActor,
    session: DbSession,
    org_id: uuid.UUID,
    body: PlatformOrgStatusChange,
) -> PlatformOrgSummary:
    return await _transition(session, actor, org_id, "suspended", body.reason)


@router.post("/{org_id}/reinstate", response_model=PlatformOrgSummary)
async def reinstate_org(
    actor: PlatformActor,
    session: DbSession,
    org_id: uuid.UUID,
    body: PlatformOrgStatusChange,
) -> PlatformOrgSummary:
    return await _transition(session, actor, org_id, "active", body.reason)


@router.post("/{org_id}/archive", response_model=PlatformOrgSummary)
async def archive_org(
    actor: PlatformActor,
    session: DbSession,
    org_id: uuid.UUID,
    body: PlatformOrgStatusChange,
) -> PlatformOrgSummary:
    return await _transition(session, actor, org_id, "archived", body.reason)


def _normalise_domain(raw: str) -> str:
    value = (raw or "").strip().lower().lstrip("@").strip()
    if not value or "." not in value or " " in value:
        raise Validation(
            "That does not look like an email domain. Give the part after the "
            "@ sign, for example example.com.",
            details={"given": raw},
        )
    return value


@router.get("/{org_id}/domains", response_model=PlatformOrgDomainList)
async def list_org_domains(
    actor: PlatformActor, session: DbSession, org_id: uuid.UUID
) -> PlatformOrgDomainList:
    await _load(session, org_id)
    rows = (
        await session.execute(
            select(OrgEmailDomain)
            .where(OrgEmailDomain.org_id == org_id)
            .order_by(OrgEmailDomain.is_primary.desc(), OrgEmailDomain.domain)
        )
    ).scalars().all()
    return PlatformOrgDomainList(
        items=[
            PlatformOrgDomain(
                id=d.id, domain=d.domain, is_primary=d.is_primary,
                is_verified=d.is_verified, created_at=d.created_at,
            )
            for d in rows
        ]
    )


@router.post(
    "/{org_id}/domains",
    response_model=PlatformOrgDomain,
    status_code=status.HTTP_201_CREATED,
)
async def claim_org_domain(
    actor: PlatformActor, session: DbSession, org_id: uuid.UUID,
    body: PlatformOrgDomainCreate,
) -> PlatformOrgDomain:
    org = await _load(session, org_id)
    domain = _normalise_domain(body.domain)

    existing = (
        await session.execute(
            select(OrgEmailDomain).where(func.lower(OrgEmailDomain.domain) == domain)
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.org_id == org_id:
            raise Conflict(f"This organization already holds {domain}.")
        raise Conflict(
            f"{domain} is already claimed by another organization. A domain "
            "maps to exactly one tenant, so it has to be released there first."
        )

    row = OrgEmailDomain(
        org_id=org_id, domain=domain,
        is_primary=body.is_primary, is_verified=False,
    )
    session.add(row)
    await session.flush()

    session.add(
        AuditLog(
            org_id=org_id,
            user_id=actor.user_id,
            action="org.domain_claimed",
            entity_type="org_email_domains",
            entity_id=row.id,
            context={
                "slug": org.slug,
                "domain": domain,
                "is_primary": bool(body.is_primary),
                "actor_org_id": str(actor.org_id) if actor.org_id else None,
            },
        )
    )
    await session.flush()
    log.info(
        "platform.org_domain_claimed",
        org_id=str(org_id), domain=domain, actor_user_id=str(actor.user_id),
    )
    return PlatformOrgDomain(
        id=row.id, domain=row.domain, is_primary=row.is_primary,
        is_verified=row.is_verified, created_at=row.created_at,
    )


@router.delete("/{org_id}/domains/{domain_id}", status_code=status.HTTP_204_NO_CONTENT)
async def release_org_domain(
    actor: PlatformActor, session: DbSession, org_id: uuid.UUID, domain_id: uuid.UUID
) -> Response:
    org = await _load(session, org_id)
    row = (
        await session.execute(
            select(OrgEmailDomain)
            .where(OrgEmailDomain.id == domain_id)
            .where(OrgEmailDomain.org_id == org_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("That domain is not claimed by this organization.")

    remaining = (
        await session.execute(
            select(func.count())
            .select_from(OrgEmailDomain)
            .where(OrgEmailDomain.org_id == org_id)
            .where(OrgEmailDomain.id != domain_id)
        )
    ).scalar_one()
    if remaining == 0 and org.admits_users:
        raise Conflict(
            f"{row.domain} is the only domain reaching this organization. "
            "Removing it would lock every one of its users out, with no way to "
            "sign in and fix it. Claim the replacement first."
        )

    released = row.domain
    session.add(
        AuditLog(
            org_id=org_id,
            user_id=actor.user_id,
            action="org.domain_released",
            entity_type="org_email_domains",
            entity_id=row.id,
            context={
                "slug": org.slug,
                "domain": released,
                "was_primary": bool(row.is_primary),
                "actor_org_id": str(actor.org_id) if actor.org_id else None,
            },
        )
    )
    await session.flush()
    await session.delete(row)
    await session.flush()
    log.info(
        "platform.org_domain_released",
        org_id=str(org_id), domain=released, actor_user_id=str(actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
