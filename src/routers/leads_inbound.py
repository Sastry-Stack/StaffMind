"""Email-inbound lead capture. Spec: FR-L-03, §05.03.

H-2 closure. This is the only route that DOES NOT carry a normal JWT — it
is called by the SMTP gateway / webhook forwarder using a shared-secret
header. The endpoint:

  1. Verifies the shared secret (HMAC-equal compare).
  2. Resolves the org via `org_slug` in the body (extracted from the
     recipient address by the gateway, e.g. `leads+pinacca@pinacca.com`).
  3. Resolves a region from `region_code` or falls back to the org's
     default region.
  4. Resolves a default owner — the first active `marketing_lead` for the
     org, or `org_admin` as fallback.
  5. Constructs a *system* `ActorContext` for the org (role=
     `delivery_pmo_system`, leadership scope; this actor is not region-
     bound and not restricted-partner).
  6. Calls `LeadService.create_from_email`, idempotent on Message-ID.
"""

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
        # Even in dev, refuse the call unless a secret is configured so we
        # never silently accept anonymous inbound. (NFR-09 hardening.)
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

    # 1. Resolve org
    org = (await session.execute(
        select(Organization).where(Organization.slug == body.org_slug)
    )).scalar_one_or_none()
    if org is None:
        raise NotFound(f"Unknown org_slug: {body.org_slug!r}.")

    # 2. Resolve region, WITHIN the org this request named (finding C-10).
    # Explicit region_code wins; otherwise fall back to the routed owner's own
    # region (resolved below).
    #
    # The comment that stood here said regions were global reference data and
    # that an `org_id` predicate had 500'd every webhook call — true at the
    # time, because the column did not exist. It does now (0083), so the
    # predicate is both possible and required: this is an unauthenticated
    # route whose region code arrives in the request body, and without a scope
    # it filed an inbound lead under whichever tenant owned that code.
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

    # 3. Resolve default owner — marketing_lead, then org_admin
    owner_stmt = (
        select(User)
        .where(User.org_id == org.id)
        .where(User.is_active.is_(True))
        .where(User.role.in_([UserRole.MARKETING_LEAD, UserRole.ORG_ADMIN]))
        .order_by(
            # Prefer marketing_lead first, then org_admin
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
    # No explicit region_code → the routed owner's own region.
    region_id = region.id if region is not None else owner.region_id
    if region_id is None:
        raise Validation(
            "No region resolvable for this org; cannot route inbound email.",
            details={"org_slug": body.org_slug},
        )

    # 4. Build a system actor scoped to the org. delivery_pmo_system is
    # leadership-class so reads are unfiltered by region.
    system_actor = ActorContext(
        org_id=org.id,
        user_id=owner.id,  # audit attribution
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


# ----------------------------------------------------------- Teams capture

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
    """V&R §3.2 SC #3 — Teams-first lead capture, with 30s SLA tracking.

    Measures milliseconds from request start (captured at function entry,
    which is FastAPI's earliest user-code hook) to the moment the lead
    row is flushed/persisted. Stores the elapsed ms on
    `leads.capture_duration_ms` so the sales-leader dashboard can show
    a live p50/p95 against the 30,000 ms target.

    All enrichment (account match, MQL scoring, contact resolution) is
    deferred to async workers — the synchronous critical path here is
    only the minimal lead row, to maximize the chance of staying under
    the SLA even when downstream services are slow.
    """
    t_start = time.perf_counter()

    cfg = get_settings()
    expected = getattr(cfg, "TEAMS_INBOUND_SHARED_SECRET", None) or cfg.EMAIL_INBOUND_SHARED_SECRET
    if not expected:
        raise Unauthorized("Teams-inbound endpoint is not configured.")
    if not x_teams_inbound_token or not hmac.compare_digest(x_teams_inbound_token, expected):
        raise Unauthorized("Invalid Teams-inbound credential.")

    # Resolve org
    org = (await session.execute(
        select(Organization).where(Organization.slug == org_slug)
    )).scalar_one_or_none()
    if org is None:
        raise NotFound(f"Unknown org_slug: {org_slug!r}.")

    # Resolve owner — marketing_lead first, then org_admin. Regions are
    # GLOBAL reference data (no org_id column — the old per-org query
    # 500'd every call); the Teams bot has no region affinity, so the
    # lead lands in the routed owner's own region (re-regionable later).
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

    # DA Wave-2 fix: measure FULL end-to-end including flush. Previously we
    # measured before create_from_teams, which under-counted by 5-30ms (the
    # actual persistence latency). Now we create first, then time, then
    # patch the captured duration onto the row.
    lead = await svc.create_from_teams(
        subject=body.subject,
        teams_user_id=body.teams_user_id,
        teams_channel_id=body.teams_channel_id,
        notes=body.notes,
        region_id=owner.region_id,
        default_owner_user_id=owner.id,
        account_id=body.account_id,
        capture_duration_ms=None,  # patched below after end-to-end measurement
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
