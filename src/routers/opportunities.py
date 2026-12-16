"""Opportunity routes. Spec: §04.5."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from src.core.deps import CurrentActor, DbSession
from src.models.account import Account
from src.models.contact import Contact
from src.models.opportunity import CloseOutcome, EngagementType, OppHeat, OppStage
from src.models.region import Region
from src.models.service_offering import ServiceOffering
from src.models.sow_claim import ClaimStatusSurface
from src.models.user import User
from src.routers._filters import (
    MONEY_MAX_14_2,
    parse_csv_enum,
    parse_csv_region,
    parse_csv_uuid,
)
from src.schemas.common import BulkIdsRequest, BulkOperationResponse, PaginatedResponse
from src.schemas.lead import ReassignRequest
from src.schemas.contact import ContactResponse
from src.schemas.opportunity import (
    ClmStatusInfo,
    CloseLostRequest,
    CloseWonRequest,
    DownSizeRequest,
    HeatRequest,
    OpportunityCreate,
    OpportunityDetailsUpdate,
    OpportunityResponse,
    PartnerRequest,
    PartnerResponse,
    ProbabilityRequest,
    PromiseRequest,
    ProposalUrlBody,
    ReopenClosedLostRequest,
    RevertWonRequest,
    ServiceOfferingRef,
    StageChangeRequest,
    SubStatusRequest,
)
from src.services.opportunity_service import OpportunityService

router = APIRouter(prefix="/api/v1/opportunities", tags=["opportunities"])


def _to_response(o) -> OpportunityResponse:  # type: ignore[no-untyped-def]
    """Plain model -> response without denormalized display fields.

    Use `_to_response_enriched` (single) or `_resolve_display_fields` (batch)
    when display names are needed. Single-opp endpoints below call the batch
    helper too — the marginal cost is three FK look-ups.
    """
    return OpportunityResponse.model_validate(o, from_attributes=True)


async def _resolve_display_fields(
    session, opps: Iterable, org_id: uuid.UUID
) -> list[OpportunityResponse]:
    """Batch-resolve account_name / owner_name / region_name / days_in_stage
    for a list of opportunities. Avoids N+1 by issuing exactly three queries.

    Returns OpportunityResponse list in the input order.
    """
    opps = list(opps)
    if not opps:
        return []
    account_ids = {o.account_id for o in opps if o.account_id}
    user_ids = {o.owner_user_id for o in opps if o.owner_user_id}
    region_ids = {o.region_id for o in opps if o.region_id}
    contact_ids = {o.primary_contact_id for o in opps if o.primary_contact_id}
    offering_ids = {o.service_offering_id for o in opps if o.service_offering_id}

    account_names: dict[uuid.UUID, str] = {}
    if account_ids:
        rows = (
            await session.execute(
                select(Account.id, Account.name).where(Account.id.in_(account_ids))
            )
        ).all()
        account_names = {r[0]: r[1] for r in rows}

    user_names: dict[uuid.UUID, str] = {}
    if user_ids:
        rows = (
            await session.execute(
                select(User.id, User.first_name, User.last_name).where(
                    User.id.in_(user_ids)
                )
            )
        ).all()
        user_names = {r[0]: f"{r[1]} {r[2]}".strip() for r in rows}

    region_names: dict[uuid.UUID, str] = {}
    if region_ids:
        rows = (
            await session.execute(
                select(Region.id, Region.name)
                .where(Region.org_id == org_id)
                .where(Region.id.in_(region_ids))
            )
        ).all()
        region_names = {r[0]: r[1] for r in rows}

    contact_names: dict[uuid.UUID, str] = {}
    if contact_ids:
        rows = (
            await session.execute(
                select(Contact.id, Contact.first_name, Contact.last_name).where(
                    Contact.id.in_(contact_ids)
                )
            )
        ).all()
        contact_names = {r[0]: f"{r[1] or ''} {r[2] or ''}".strip() or 'Contact' for r in rows}

    offering_names: dict[uuid.UUID, str] = {}
    if offering_ids:
        rows = (
            await session.execute(
                select(ServiceOffering.id, ServiceOffering.name).where(
                    ServiceOffering.id.in_(offering_ids)
                )
            )
        ).all()
        offering_names = {r[0]: r[1] for r in rows}

    # CLM mirror — one row per opportunity_id in claim_status_surface.
    # Batched so the list endpoint stays one query for all opps. Missing
    # rows are perfectly fine — they mean the deal hasn't been touched by
    # legal yet (Claim has no record), and the UI renders an "not started"
    # placeholder. Iron Rule 2: read-only mirror.
    opp_ids = {o.id for o in opps if o.id}
    clm_by_opp: dict[uuid.UUID, ClaimStatusSurface] = {}
    if opp_ids:
        rows = (
            await session.execute(
                select(ClaimStatusSurface).where(
                    ClaimStatusSurface.opportunity_id.in_(opp_ids)
                )
            )
        ).scalars().all()
        clm_by_opp = {r.opportunity_id: r for r in rows}

    # Additional (non-primary) service offerings — informational multi-service
    # tags, batched so the list endpoint stays query-efficient.
    addl_by_opp: dict[uuid.UUID, list[ServiceOfferingRef]] = {}
    if opp_ids:
        from src.models.opportunity import OpportunityServiceOffering
        join_rows = (
            await session.execute(
                select(
                    OpportunityServiceOffering.opportunity_id,
                    OpportunityServiceOffering.service_offering_id,
                ).where(OpportunityServiceOffering.opportunity_id.in_(opp_ids))
            )
        ).all()
        missing = {r[1] for r in join_rows if r[1] not in offering_names}
        if missing:
            more = (
                await session.execute(
                    select(ServiceOffering.id, ServiceOffering.name).where(
                        ServiceOffering.id.in_(missing)
                    )
                )
            ).all()
            offering_names.update({r[0]: r[1] for r in more})
        for opp_id, off_id in join_rows:
            addl_by_opp.setdefault(opp_id, []).append(
                ServiceOfferingRef(id=off_id, name=offering_names.get(off_id))
            )

    now = datetime.now(UTC)
    out: list[OpportunityResponse] = []
    for o in opps:
        resp = OpportunityResponse.model_validate(o, from_attributes=True)
        resp.additional_service_offerings = addl_by_opp.get(o.id, [])
        resp.account_name = account_names.get(o.account_id)
        resp.owner_name = user_names.get(o.owner_user_id)
        resp.region_name = region_names.get(o.region_id)
        if o.primary_contact_id is not None:
            resp.primary_contact_name = contact_names.get(o.primary_contact_id)
        if o.service_offering_id is not None:
            resp.service_offering_name = offering_names.get(o.service_offering_id)
        clm_row = clm_by_opp.get(o.id)
        if clm_row is not None:
            resp.clm_status = ClmStatusInfo(
                nda_status=clm_row.nda_status.value if clm_row.nda_status else None,
                msa_status=clm_row.msa_status.value if clm_row.msa_status else None,
                sow_status=clm_row.sow_status.value if clm_row.sow_status else None,
                redline_state=clm_row.redline_state.value if clm_row.redline_state else None,
                last_synced_at=clm_row.last_synced_at,
            )
        if o.stage_changed_at is not None:
            try:
                resp.days_in_stage = max(0, (now - o.stage_changed_at).days)
            except Exception:
                resp.days_in_stage = 0
        out.append(resp)
    return out


async def _to_response_enriched(session, opp) -> OpportunityResponse:  # type: ignore[no-untyped-def]
    """Single-opp enrichment helper used by mutation endpoints so they
    return the same shape as the list endpoint.

    Scoped by the ROW's own org — see the twin in routers/leads.py for why
    that is the correct key and not merely the convenient one.
    """
    rows = await _resolve_display_fields(session, [opp], opp.org_id)
    return rows[0]


@router.get("", response_model=PaginatedResponse[OpportunityResponse])
async def list_opportunities(
    actor: CurrentActor, session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    stage: Annotated[str | None, Query(description="One value or comma-list of open stages.")] = None,
    close_outcome: Annotated[str | None, Query(description="One value or comma-list of close outcomes.")] = None,
    heat: Annotated[str | None, Query(description="One value or comma-list of ratings.")] = None,
    engagement_type: Annotated[str | None, Query(description="One value or comma-list of engagement types.")] = None,
    region_id: Annotated[str | None, Query(
        description=(
            'One value or comma-list of region ids. The literal "unassigned" '
            "selects the deals that carry NO region -- a real bucket, and the "
            'largest one on the production book.'
        ),
    )] = None,
    # Exposed 2026-09-23: the filter existed in `_build_list_conditions` all
    # along but had no door on the HTTP route, so a Revenue Attainment drill
    # narrowed to one service offering could not carry that narrowing here.
    service_offering_id: Annotated[
        str | None, Query(description="One value or comma-list of offering ids."),
    ] = None,
    has_promise: Annotated[bool | None, Query()] = None,
    open_only: Annotated[bool, Query(description="Exclude closed deals (close_outcome set).")] = False,
    account_id: Annotated[str | None, Query(description="One value or comma-list of account ids.")] = None,
    primary_contact_id: Annotated[str | None, Query(
        description="One value or comma-list of contact ids. Matches the deal's "
                    "PRIMARY contact — a deal with none matches no value.")] = None,
    owner_user_id: Annotated[str | None, Query(description="One value or comma-list of owner user ids.")] = None,
    q: Annotated[str | None, Query(description="Keyword filter on name / opp id.")] = None,
    close_date_from: Annotated[date | None, Query(
        description="Expected close on/after this date (half-open window with close_date_to).")] = None,
    close_date_to: Annotated[date | None, Query(
        description="Expected close BEFORE this date (exclusive).")] = None,
    outcome_from: Annotated[datetime | None, Query(
        description="Decided (won/lost) on/after this instant.")] = None,
    outcome_to: Annotated[datetime | None, Query(
        description="Decided BEFORE this instant (exclusive).")] = None,
    tcv_min: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_14_2,
        description="Expected TCV at least this much (INCLUSIVE). Compared as "
                    "stored, without FX conversion; deals with no value are "
                    "excluded.")] = None,
    tcv_max: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_14_2,
        description="Expected TCV at most this much (INCLUSIVE).")] = None,
    prob_min: Annotated[int | None, Query(
        ge=0, le=100,
        description="Probability at least this percent (INCLUSIVE). NOTE: won "
                    "deals are 100 and lost are 0, so pair with open_only to "
                    "get live deals only.")] = None,
    prob_max: Annotated[int | None, Query(
        ge=0, le=100,
        description="Probability at most this percent (INCLUSIVE).")] = None,
    booked_min: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_14_2,
        description="CLOSED amount at least this much (INCLUSIVE). Resolves "
                    "won_amount, falling back to tcv_amount for a win that "
                    "captured none -- the same figure the Closed Amount column "
                    "shows. Implies close_outcome in (won, won_provisional): an "
                    "open deal has no closed amount, so pairing this with "
                    "close_outcome=lost correctly returns nothing. Compared as "
                    "stored, without FX conversion.")] = None,
    booked_max: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_14_2,
        description="CLOSED amount at most this much (INCLUSIVE).")] = None,
    # Created window. Named `date_from`/`date_to` to match GET /leads, which
    # has carried exactly this filter from the same toolbar control since it
    # shipped -- two names for one concept is how the two pages would start
    # meaning different things by "created between X and Y".
    date_from: Annotated[str | None, Query(
        description="created_at >= (yyyy-mm-dd), INCLUSIVE.")] = None,
    date_to: Annotated[str | None, Query(
        description="created_at <= (yyyy-mm-dd), INCLUSIVE to the end of that "
                    "day. NOTE this is inclusive, unlike close_date_to / "
                    "outcome_to above, which are period boundaries.")] = None,
    # Per-COLUMN text filters, from the header funnel on each text column.
    # Distinct from `q`, which spans name + short id + account at once.
    name_contains: Annotated[str | None, Query(
        max_length=200,
        description="Deal NAME contains this text (case-insensitive).")] = None,
    account_contains: Annotated[str | None, Query(
        max_length=200,
        description="ACCOUNT name contains this text (case-insensitive).")] = None,
    sort: Annotated[str | None, Query(
        description="name|account|owner|tcv|booked|close_date|probability|"
                    "stage|heat|created|updated")] = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
) -> PaginatedResponse[OpportunityResponse]:
    svc = OpportunityService(session, actor)
    items, total = await svc.list(
        stage=parse_csv_enum(stage, OppStage, "stage"),
        close_outcome=parse_csv_enum(close_outcome, CloseOutcome, "close_outcome"),
        heat=parse_csv_enum(heat, OppHeat, "heat"),
        engagement_type=parse_csv_enum(engagement_type, EngagementType, "engagement_type"),
        # NOT parse_csv_uuid: this param alone admits the unassigned sentinel,
        # so the by-region breakdown can drill into the region-less deals.
        region_id=parse_csv_region(region_id, "region_id"),
        service_offering_id=parse_csv_uuid(service_offering_id, "service_offering_id"),
        has_promise=has_promise,
        open_only=open_only,
        account_id=parse_csv_uuid(account_id, "account_id"),
        primary_contact_id=parse_csv_uuid(primary_contact_id, "primary_contact_id"),
        owner_user_id=parse_csv_uuid(owner_user_id, "owner_user_id"),
        q=q,
        close_from=close_date_from,
        close_to=close_date_to,
        outcome_from=outcome_from,
        outcome_to=outcome_to,
        tcv_min=tcv_min,
        tcv_max=tcv_max,
        prob_min=prob_min,
        prob_max=prob_max,
        booked_min=booked_min,
        booked_max=booked_max,
        date_from=date_from,
        date_to=date_to,
        name_contains=name_contains,
        account_contains=account_contains,
        sort=sort,
        order=order,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return PaginatedResponse(
        items=await _resolve_display_fields(session, items, actor.org_id),
        total=total, page=page, page_size=page_size,
    )


@router.post("", response_model=OpportunityResponse, status_code=status.HTTP_201_CREATED)
async def create_opportunity(
    actor: CurrentActor, session: DbSession, payload: OpportunityCreate
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    opp = await svc.create(
        name=payload.name,
        account_id=payload.account_id,
        service_offering_id=payload.service_offering_id,
        additional_service_offering_ids=payload.additional_service_offering_ids,
        region_id=payload.region_id,
        tcv_currency=payload.tcv_currency,
        tcv_amount=payload.tcv_amount,
        expected_close_date=payload.expected_close_date,
        primary_contact_id=payload.primary_contact_id,
        engagement_type=payload.engagement_type,
        rfp_flag=payload.rfp_flag,
        poc_required=payload.poc_required,
        heat=payload.heat,
        probability_pct=payload.probability_pct,
        has_promise=payload.has_promise,
    )
    return await _to_response_enriched(session, opp)


@router.get("/{opportunity_id}", response_model=OpportunityResponse)
async def get_opportunity(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(session, await svc.get(opportunity_id))


@router.delete("/{opportunity_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_opportunity(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID
) -> None:
    """Admin delete (soft). org_admin / super_admin only — enforced in the
    service, which raises 403 for other roles."""
    svc = OpportunityService(session, actor)
    await svc.delete(opportunity_id)


@router.post("/bulk-delete", response_model=BulkOperationResponse)
async def bulk_delete_opportunities(
    actor: CurrentActor, session: DbSession, payload: BulkIdsRequest
) -> BulkOperationResponse:
    """Soft-delete up to 200 opportunities (recoverable). Admin in service."""
    svc = OpportunityService(session, actor)
    return BulkOperationResponse(affected=await svc.bulk_soft_delete(list(payload.ids)))


@router.post("/bulk-restore", response_model=BulkOperationResponse)
async def bulk_restore_opportunities(
    actor: CurrentActor, session: DbSession, payload: BulkIdsRequest
) -> BulkOperationResponse:
    """Undo a bulk-delete — restore soft-deleted opportunities. Admin."""
    svc = OpportunityService(session, actor)
    return BulkOperationResponse(affected=await svc.bulk_restore(list(payload.ids)))


@router.get(
    "/{opportunity_id}/contacts",
    response_model=list[ContactResponse],
)
async def list_opportunity_contacts(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID
) -> list[ContactResponse]:
    """Pass-2 FIX (A3 / FM-028): return the contacts associated with the
    opportunity's account so DealDetail can stop rendering hardcoded
    stakeholders.

    Iron Rule 4 enforced by `svc.get` (returns 404 if out-of-scope) — once
    we have access we can read contacts on the same account.
    """
    svc = OpportunityService(session, actor)
    opp = await svc.get(opportunity_id)
    rows = (
        await session.execute(
            select(Contact)
            .where(Contact.account_id == opp.account_id)
            .where(Contact.is_deleted.is_(False))
            .order_by(Contact.created_at.desc())
        )
    ).scalars().all()
    return [ContactResponse.model_validate(c, from_attributes=True) for c in rows]


@router.post("/{opportunity_id}/stage", response_model=OpportunityResponse)
async def change_stage(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, body: StageChangeRequest
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(
        session, await svc.change_stage(opportunity_id, new_stage=body.new_stage, reason=body.reason)
    )


@router.post("/{opportunity_id}/reopen", response_model=OpportunityResponse)
async def reopen_closed_lost(
    actor: CurrentActor,
    session: DbSession,
    opportunity_id: uuid.UUID,
    body: ReopenClosedLostRequest,
) -> OpportunityResponse:
    """FR-OC-09 — re-open a closed-lost opportunity within 90 days. Role:
    sales_manager+ (enforced in service). Won deals use /revert-won."""
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(
        session, await svc.reopen_closed_lost(opportunity_id, reason=body.reason)
    )


@router.post("/{opportunity_id}/revert-won", response_model=OpportunityResponse)
async def revert_won(
    actor: CurrentActor,
    session: DbSession,
    opportunity_id: uuid.UUID,
    body: RevertWonRequest,
) -> OpportunityResponse:
    """The governed Won-correction: unwind a mis-booked win with a mandatory
    reason. Hard revert is sales_manager+; a rep may revert their own
    provisional mark. Contract-backed wins and wins with recorded actuals
    are refused (enforced in the stage-law module). Fully audited; the
    close_won cascade (account activation, CS handoff, forecast state) is
    coherently unwound."""
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(
        session, await svc.revert_won(opportunity_id, reason=body.reason)
    )


@router.post("/{opportunity_id}/sub-status", response_model=OpportunityResponse)
async def set_sub_status(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, body: SubStatusRequest
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(session, await svc.set_sub_status(opportunity_id, body.sub_status))


@router.post("/{opportunity_id}/heat", response_model=OpportunityResponse)
async def set_heat(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, body: HeatRequest
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(session, await svc.set_heat(opportunity_id, body.heat))


@router.post("/{opportunity_id}/probability", response_model=OpportunityResponse)
async def set_probability(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, body: ProbabilityRequest
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(
        session, await svc.set_probability(opportunity_id, body.probability_pct)
    )


@router.post("/{opportunity_id}/promise", response_model=OpportunityResponse)
async def set_promise(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, body: PromiseRequest
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(session, await svc.set_promise(opportunity_id, body.has_promise))


@router.patch("/{opportunity_id}/details", response_model=OpportunityResponse)
async def update_details(
    actor: CurrentActor,
    session: DbSession,
    opportunity_id: uuid.UUID,
    body: OpportunityDetailsUpdate,
) -> OpportunityResponse:
    """Slice E — partial update of the side-panel inline-editable fields.

    Accepts any subset of { tcv_amount, tcv_currency, expected_close_date,
    notes }. Other mutable fields (stage, probability, heat, …) keep
    their dedicated per-field setters for audit clarity.

    ``model_fields_set`` carries which keys the client actually sent,
    so omitting a field means "leave it alone" while sending ``null``
    means "clear it".
    """
    sent = body.model_fields_set
    svc = OpportunityService(session, actor)
    opp = await svc.update_details(
        opportunity_id,
        name=body.name,
        name_set="name" in sent,
        tcv_amount=body.tcv_amount,
        tcv_amount_set="tcv_amount" in sent,
        tcv_currency=body.tcv_currency,
        tcv_currency_set="tcv_currency" in sent,
        expected_close_date=body.expected_close_date,
        expected_close_date_set="expected_close_date" in sent,
        notes=body.notes,
        notes_set="notes" in sent,
        competitor_intel=body.competitor_intel,
        competitor_intel_set="competitor_intel" in sent,
        region_id=body.region_id,
        region_id_set="region_id" in sent,
        primary_contact_id=body.primary_contact_id,
        primary_contact_id_set="primary_contact_id" in sent,
        service_offering_id=body.service_offering_id,
        service_offering_id_set="service_offering_id" in sent,
        engagement_type=body.engagement_type,
        engagement_type_set="engagement_type" in sent,
        account_id=body.account_id,
        account_id_set="account_id" in sent,
    )
    return await _to_response_enriched(session, opp)


@router.patch("/{opportunity_id}/proposal-url", response_model=OpportunityResponse)
async def set_proposal_url(
    actor: CurrentActor,
    session: DbSession,
    opportunity_id: uuid.UUID,
    body: ProposalUrlBody,
) -> OpportunityResponse:
    """FR-OP-05 — set or clear the proposal-artefact URL.

    Passing ``url: null`` clears the field. Pydantic ``HttpUrl`` validates
    a non-null URL; the service-layer guard adds an http(s)-only check.
    """
    svc = OpportunityService(session, actor)
    url_str = str(body.url) if body.url is not None else None
    opp = await svc.set_proposal_url(opportunity_id, url=url_str)
    return await _to_response_enriched(session, opp)


@router.post("/{opportunity_id}/reassign", response_model=OpportunityResponse)
async def reassign_opportunity(
    actor: CurrentActor,
    session: DbSession,
    opportunity_id: uuid.UUID,
    body: ReassignRequest,
) -> OpportunityResponse:
    """Change the deal's owner. Manager+/admin; audited; the new owner must
    be an active user in this org (shared guard). Mirrors POST
    /leads/{id}/reassign and /accounts/{id}/reassign."""
    svc = OpportunityService(session, actor)
    opp = await svc.reassign(opportunity_id, body.new_owner_user_id)
    return await _to_response_enriched(session, opp)


@router.post("/{opportunity_id}/close-won", response_model=OpportunityResponse)
async def close_won(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, body: CloseWonRequest
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(
        session,
        await svc.close_won(
            opportunity_id,
            provisional=body.provisional,
            # `resolved_reasons`, never body.reason/body.reasons directly — the
            # schema owns folding the deprecated single form into the list.
            reasons=body.resolved_reasons,
            notes=body.notes,
            won_exception_reason=body.won_exception_reason,
            evidence_ref=body.evidence_ref,
            # The human's stated outcome. `won_amount_source` is not accepted
            # from the wire on purpose: a REST caller may only ever claim
            # `rep_entry`, and letting a client assert `clm_contract` would let
            # it outrank the real CLM path (see `booked_amount.supersedes`).
            won_amount=body.won_amount,
            won_currency=body.won_currency,
        ),
    )


@router.post("/{opportunity_id}/close-lost", response_model=OpportunityResponse)
async def close_lost(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, body: CloseLostRequest
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(
        session,
        await svc.close_lost(
            opportunity_id,
            reason=body.reason,
            competitor=body.competitor,
            notes=body.notes,
        ),
    )


@router.post("/{opportunity_id}/down-size", response_model=OpportunityResponse)
async def down_size(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, body: DownSizeRequest
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    return await _to_response_enriched(
        session,
        await svc.apply_down_size(
            opportunity_id,
            new_tcv=body.new_tcv,
            currency=body.currency,
            new_end_date=body.new_end_date,
            reason=body.reason,
            supporting_email_ref=body.supporting_email_ref,
        ),
    )


@router.post("/{opportunity_id}/partners", response_model=OpportunityResponse)
async def add_partner(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, body: PartnerRequest
) -> OpportunityResponse:
    svc = OpportunityService(session, actor)
    await svc.add_partner(
        opportunity_id, partner_name=body.partner_name, partner_type=body.partner_type
    )
    return await _to_response_enriched(session, await svc.get(opportunity_id))


@router.get(
    "/{opportunity_id}/partners",
    response_model=list[PartnerResponse],
)
async def list_partners(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID
) -> list[PartnerResponse]:
    """Slice F — list partners attached to this opportunity."""
    svc = OpportunityService(session, actor)
    rows = await svc.list_partners(opportunity_id)
    return [PartnerResponse.model_validate(r, from_attributes=True) for r in rows]


@router.delete(
    "/{opportunity_id}/partners/{partner_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def remove_partner(
    actor: CurrentActor,
    session: DbSession,
    opportunity_id: uuid.UUID,
    partner_id: uuid.UUID,
) -> None:
    """Slice F — detach a partner from this opportunity. 404 if the
    partner doesn't belong to this opp (or to this tenant)."""
    svc = OpportunityService(session, actor)
    await svc.remove_partner(opportunity_id, partner_id)


@router.get(
    "/{opportunity_id}/goals",
    response_model=list[uuid.UUID],
)
async def list_tagged_goals(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID
) -> list[uuid.UUID]:
    """Slice F — return the goal IDs tagged on this opportunity.

    The frontend cross-references against GET /goals to render names
    + targets, so this endpoint stays minimal (just IDs).
    """
    svc = OpportunityService(session, actor)
    return await svc.list_tagged_goals(opportunity_id)


@router.post(
    "/{opportunity_id}/goals/{goal_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def tag_goal(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, goal_id: uuid.UUID
) -> None:
    svc = OpportunityService(session, actor)
    await svc.tag_goal(opportunity_id, goal_id)


@router.delete(
    "/{opportunity_id}/goals/{goal_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def untag_goal(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID, goal_id: uuid.UUID
) -> None:
    svc = OpportunityService(session, actor)
    await svc.untag_goal(opportunity_id, goal_id)
