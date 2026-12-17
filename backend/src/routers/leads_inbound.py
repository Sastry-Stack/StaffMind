
from __future__ import annotations

import hmac
import time

from fastapi import APIRouter, Header, Request, status
from sqlalchemy import select

from src.core.config import get_settings
from src.core.deps import DbSession
from src.core.exceptions import NotFound, Unauthorized, Validation
from src.models.organization import Organization
from src.models.region import Region
from src.models.user import User, UserRole
from src.schemas.lead import LeadFromEmailRequest, LeadFromTeamsRequest, LeadResponse
from src.services.base import ActorContext
from src.services.lead_service import LeadService

router = APIRouter(prefix="/api/v1/leads", tags=["leads-inbound"])


def _check_shared_secret(provided: str | None) -> None:
    cfg = get_settings()
    if not cfg.EMAIL_INBOUND_SHARED_SECRET:
        raise Unauthorized("Email-inbound endpoint is not configured.")
    if not provided or not hmac.compare_digest(provided, cfg.EMAIL_INBOUND_SHARED_SECRET):
        raise Unauthorized("Invalid email-inbound credential.")


@router.post(
    "/from-email",
    response_model=LeadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def lead_from_email(
    session: DbSession,
    body: LeadFromEmailRequest,
    x_email_inbound_token: str | None = Header(default=None, alias="X-Email-Inbound-Token"),
) -> LeadResponse:
    _check_shared_secret(x_email_inbound_token)

    org = (await session.execute(
        select(Organization).where(Organization.slug == body.org_slug)
    )).scalar_one_or_none()
    if org is None:
        raise NotFound(f"Unknown org_slug: {body.org_slug!r}.")

    region = None
    if body.region_code:
        region = (await session.execute(
            select(Region)
            .where(Region.org_id == org.id)
            .where(Region.code == body.region_code)
            .where(Region.is_active.is_(True))
            .limit(1)
        )).scalar_one_or_none()
        if region is None:
            raise Validation(
                "Unknown region_code; cannot route inbound email.",
                details={"org_slug": body.org_slug, "region_code": body.region_code},
            )

    owner_stmt = (
        select(User)
        .where(User.org_id == org.id)
        .where(User.is_active.is_(True))
        .where(User.role.in_([UserRole.MARKETING_LEAD, UserRole.ORG_ADMIN]))
        .order_by(
            User.role.asc(),
            User.created_at.asc(),
        )
        .limit(1)
    )
    owner = (await session.execute(owner_stmt)).scalar_one_or_none()
    if owner is None:
        raise Validation(
            "Org has no marketing_lead or org_admin to route inbound leads to.",
            details={"org_slug": body.org_slug},
        )
    region_id = region.id if region is not None else owner.region_id
    if region_id is None:
        raise Validation(
            "No region resolvable for this org; cannot route inbound email.",
            details={"org_slug": body.org_slug},
        )

    system_actor = ActorContext(
        org_id=org.id,
        user_id=owner.id,
        role=UserRole.DELIVERY_PMO_SYSTEM.value,
        region_id=region_id,
        is_restricted_partner=False,
    )

    svc = LeadService(session, system_actor)
    lead = await svc.create_from_email(
        sender_address=body.sender_address,
        sender_name=body.sender_name,
        subject=body.subject,
        body_text=body.body_text,
        region_id=region_id,
        source_channel=body.source_channel,
        received_at=body.received_at,
        message_id=body.message_id,
        default_owner_user_id=owner.id,
    )
    return LeadResponse(
        id=lead.id,
        subject=lead.subject,
        source_channel=lead.source_channel,
        source_sub_channel=lead.source_sub_channel,
        status=lead.status,
        mql_status=lead.mql_status,
        sql_status=lead.sql_status,
        has_promise=lead.has_promise,
        account_id=lead.account_id,
        primary_contact_id=lead.primary_contact_id,
        owner_user_id=lead.owner_user_id,
        region_id=lead.region_id,
        first_contact_at=lead.first_contact_at,
        created_at=lead.created_at,
    )


@router.post(
    "/from-teams",
    response_model=LeadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def lead_from_teams(
    request: Request,
    session: DbSession,
    body: LeadFromTeamsRequest,
    org_slug: str,
    x_teams_inbound_token: str | None = Header(default=None, alias="X-Teams-Inbound-Token"),
) -> LeadResponse:
    t_start = time.perf_counter()

    cfg = get_settings()
    expected = getattr(cfg, "TEAMS_INBOUND_SHARED_SECRET", None) or cfg.EMAIL_INBOUND_SHARED_SECRET
    if not expected:
        raise Unauthorized("Teams-inbound endpoint is not configured.")
    if not x_teams_inbound_token or not hmac.compare_digest(x_teams_inbound_token, expected):
        raise Unauthorized("Invalid Teams-inbound credential.")

    org = (await session.execute(
        select(Organization).where(Organization.slug == org_slug)
    )).scalar_one_or_none()
    if org is None:
        raise NotFound(f"Unknown org_slug: {org_slug!r}.")

    owner_stmt = (
        select(User)
        .where(User.org_id == org.id)
        .where(User.is_active.is_(True))
        .where(User.role.in_([UserRole.MARKETING_LEAD, UserRole.ORG_ADMIN]))
        .order_by(User.role.asc(), User.created_at.asc())
        .limit(1)
    )
    owner = (await session.execute(owner_stmt)).scalar_one_or_none()
    if owner is None:
        raise Validation(
            "Org has no marketing_lead or org_admin to route Teams leads to.",
            details={"org_slug": org_slug},
        )
    if owner.region_id is None:
        raise Validation(
            "No region resolvable for this org; cannot route Teams capture.",
            details={"org_slug": org_slug},
        )

    system_actor = ActorContext(
        org_id=org.id,
        user_id=owner.id,
        role=UserRole.DELIVERY_PMO_SYSTEM.value,
        region_id=owner.region_id,
        is_restricted_partner=False,
    )

    svc = LeadService(session, system_actor)

    lead = await svc.create_from_teams(
        subject=body.subject,
        teams_user_id=body.teams_user_id,
        teams_channel_id=body.teams_channel_id,
        notes=body.notes,
        region_id=owner.region_id,
        default_owner_user_id=owner.id,
        account_id=body.account_id,
        capture_duration_ms=None,
    )
    elapsed_ms = int((time.perf_counter() - t_start) * 1000)
    lead.capture_duration_ms = elapsed_ms
    await session.flush()

    return LeadResponse(
        id=lead.id,
        subject=lead.subject,
        source_channel=lead.source_channel,
        source_sub_channel=lead.source_sub_channel,
        status=lead.status,
        mql_status=lead.mql_status,
        sql_status=lead.sql_status,
        has_promise=lead.has_promise,
        account_id=lead.account_id,
        primary_contact_id=lead.primary_contact_id,
        owner_user_id=lead.owner_user_id,
        region_id=lead.region_id,
        first_contact_at=lead.first_contact_at,
        created_at=lead.created_at,
    )
