"""Lead routes. Spec: §04.4."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from decimal import Decimal
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Query, status
from pydantic import BaseModel
from sqlalchemy import select

from src.core.deps import CurrentActor, DbSession
from src.models.account import Account
from src.models.contact import Contact
from src.models.lead import Lead, LeadStatus, MqlStatus, SqlStatus
from src.models.region import Region
from src.models.user import User
from src.routers._filters import (
    MONEY_MAX_18_2,
    parse_csv_enum,
    parse_csv_str,
    parse_csv_uuid,
)
from src.schemas.common import BulkIdsRequest, BulkOperationResponse, PaginatedResponse
from src.schemas.lead import (
    ChangeStatusRequest,
    CloseLeadRequest,
    LeadBantUpdate,
    LeadCreate,
    LeadReopenRequest,
    LeadResponse,
    LeadScoreRequest,
    LeadUpdate,
    MqlApproveRequest,
    MqlRejectRequest,
    PromiseRequest,
    ReassignRequest,
    SqlActionRequest,
)
from src.schemas.opportunity import ConvertLeadRequest, OpportunityResponse
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/api/v1/leads", tags=["leads"])


def _to_response(l: Lead, names: dict[str, str | None] | None = None) -> LeadResponse:
    """Build a LeadResponse with optional pre-resolved display names.

    Slice B.1 — when `names` is supplied (from `_resolve_display_fields`),
    the response carries human-readable account / contact / owner / region
    labels so the frontend doesn't have to round-trip per row.
    """
    names = names or {}
    return LeadResponse(
        id=l.id, subject=l.subject,
        source_channel=l.source_channel, source_sub_channel=l.source_sub_channel,
        status=l.status, mql_status=l.mql_status, sql_status=l.sql_status,
        is_deleted=bool(l.is_deleted),
        mql_score=float(l.mql_score) if l.mql_score is not None else None,
        mql_scored_at=l.mql_scored_at,
        mql_approved_at=l.mql_approved_at,
        mql_approved_by=l.mql_approved_by,
        mql_approved_by_name=names.get("mql_approver"),
        sql_approved_at=l.sql_approved_at,
        sql_approved_by=l.sql_approved_by,
        sql_approved_by_name=names.get("sql_approver"),
        has_promise=l.has_promise,
        account_id=l.account_id, primary_contact_id=l.primary_contact_id,
        owner_user_id=l.owner_user_id, region_id=l.region_id,
        first_contact_at=l.first_contact_at, created_at=l.created_at,
        estimated_value=l.estimated_value,
        currency=l.currency,
        contact_first_name=l.contact_first_name,
        contact_last_name=l.contact_last_name,
        contact_email=l.contact_email,
        contact_phone=l.contact_phone,
        contact_title=l.contact_title,
        company_name=l.company_name,
        company_website=l.company_website,
        company_industry_type_id=l.company_industry_type_id,
        company_employee_count=l.company_employee_count,
        company_city=l.company_city,
        company_country=l.company_country,
        description=l.description,
        account_name=names.get("account"),
        primary_contact_name=names.get("contact"),
        owner_name=names.get("owner"),
        region_name=names.get("region"),
        bant_state=dict(l.bant_state) if l.bant_state else None,
        converted_opportunity_id=l.converted_opportunity_id,
        source_system=l.source_system,
        source_record_id=l.source_record_id,
    )


async def _to_response_enriched(session, lead: Lead) -> LeadResponse:
    """Single-row helper — calls the batch resolver for one lead. Keeps the
    per-row endpoints (PATCH, MQL approve, etc.) returning consistently
    denormalized payloads without each one having to repeat the wiring.

    Scopes the resolver by the ROW's own org rather than threading the actor
    through ~15 call sites. That is the right key here as well as the cheap
    one: the lead was loaded through a tenant-scoped service, so its `org_id`
    IS the actor's org, and "name this row's region" is a question about the
    row's tenant."""
    rows = await _resolve_display_fields(session, [lead], lead.org_id)
    return rows[0]


async def _resolve_display_fields(
    session, leads: Iterable[Lead], org_id: uuid.UUID
) -> list[LeadResponse]:
    """Batch-resolve account / primary_contact / owner / region names for a
    list of leads. Single round-trip per FK type — avoids the N+1 the UI
    used to hide by showing UUIDs / em-dashes.

    Returns LeadResponse list in the input order.
    """
    leads = list(leads)
    if not leads:
        return []

    account_ids = {l.account_id for l in leads if l.account_id}
    contact_ids = {l.primary_contact_id for l in leads if l.primary_contact_id}
    # Approvers ride the SAME batched user lookup as owners — a separate query
    # per gate would be two more round-trips for a name.
    user_ids = {l.owner_user_id for l in leads if l.owner_user_id}
    user_ids |= {l.mql_approved_by for l in leads if l.mql_approved_by}
    user_ids |= {l.sql_approved_by for l in leads if l.sql_approved_by}
    region_ids = {l.region_id for l in leads if l.region_id}

    account_names: dict[uuid.UUID, str] = {}
    if account_ids:
        rows = (
            await session.execute(
                select(Account.id, Account.name).where(Account.id.in_(account_ids))
            )
        ).all()
        account_names = {r[0]: r[1] for r in rows}

    contact_names: dict[uuid.UUID, str] = {}
    if contact_ids:
        rows = (
            await session.execute(
                select(Contact.id, Contact.first_name, Contact.last_name).where(
                    Contact.id.in_(contact_ids)
                )
            )
        ).all()
        contact_names = {
            r[0]: f"{r[1] or ''} {r[2] or ''}".strip() or "—" for r in rows
        }

    user_names: dict[uuid.UUID, str] = {}
    if user_ids:
        rows = (
            await session.execute(
                select(User.id, User.first_name, User.last_name).where(
                    User.id.in_(user_ids)
                )
            )
        ).all()
        user_names = {
            r[0]: f"{r[1] or ''} {r[2] or ''}".strip() or "—" for r in rows
        }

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

    return [
        _to_response(
            l,
            {
                "account": account_names.get(l.account_id) if l.account_id else None,
                "contact": contact_names.get(l.primary_contact_id) if l.primary_contact_id else None,
                "owner": user_names.get(l.owner_user_id),
                "region": region_names.get(l.region_id),
                "mql_approver": user_names.get(l.mql_approved_by) if l.mql_approved_by else None,
                "sql_approver": user_names.get(l.sql_approved_by) if l.sql_approved_by else None,
            },
        )
        for l in leads
    ]


@router.get("", response_model=PaginatedResponse[LeadResponse])
async def list_leads(
    actor: CurrentActor, session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    status_: Annotated[str | None, Query(alias="status", description="One value or comma-list.")] = None,
    mql_status: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    sql_status: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    has_promise: Annotated[bool | None, Query()] = None,
    owner_user_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    source_channel: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    region_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    primary_contact_id: Annotated[str | None, Query(
        description="The LINKED contact. One value or comma-list of ids."
    )] = None,
    contact_contains: Annotated[str | None, Query(
        description="The person on the lead, linked OR typed at capture."
    )] = None,
    include_terminal: Annotated[bool, Query(
        description="When true, includes soft-deleted leads whose status is "
                    "'converted' or 'disqualified' so pipeline counts can "
                    "reflect the full lifecycle. Default is the legacy "
                    "is_deleted=false-only behaviour."
    )] = False,
    q: Annotated[str | None, Query()] = None,
    sort: Annotated[str | None, Query(description="subject|created|status|value")] = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
    subject_contains: Annotated[str | None, Query(
        max_length=200,
        description="Lead SUBJECT contains this text (case-insensitive).")] = None,
    account_id: Annotated[str | None, Query(
        description="One value or comma-list of account ids. Matches leads "
                    "against an EXISTING account only - a net-new-company "
                    "lead has no account id to match.")] = None,
    account_contains: Annotated[str | None, Query(
        max_length=200,
        description="Company / account name contains this text. Matches BOTH "
                    "the typed net-new company and a linked account.")] = None,
    date_from: Annotated[str | None, Query(description="created_at >= (yyyy-mm-dd)")] = None,
    date_to: Annotated[str | None, Query(description="created_at <= (yyyy-mm-dd)")] = None,
    value_min: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_18_2,
        description="Estimated value at least this much (INCLUSIVE). Compared "
                    "as stored, without FX conversion; leads with no value are "
                    "excluded.")] = None,
    value_max: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_18_2,
        description="Estimated value at most this much (INCLUSIVE).")] = None,
) -> PaginatedResponse[LeadResponse]:
    svc = LeadService(session, actor)
    items, total = await svc.list(
        status=parse_csv_enum(status_, LeadStatus, "status"),
        mql_status=parse_csv_enum(mql_status, MqlStatus, "mql_status"),
        sql_status=parse_csv_enum(sql_status, SqlStatus, "sql_status"),
        has_promise=has_promise,
        owner_user_id=parse_csv_uuid(owner_user_id, "owner_user_id"),
        source_channel=parse_csv_str(source_channel),
        include_terminal=include_terminal,
        q=q, sort=sort, order=order, date_from=date_from, date_to=date_to,
        value_min=value_min, value_max=value_max,
        subject_contains=subject_contains, account_contains=account_contains,
        account_id=parse_csv_uuid(account_id, "account_id"),
        region_id=parse_csv_uuid(region_id, "region_id"),
        primary_contact_id=parse_csv_uuid(primary_contact_id, "primary_contact_id"),
        contact_contains=contact_contains,
        limit=page_size, offset=(page - 1) * page_size,
    )
    enriched = await _resolve_display_fields(session, items, actor.org_id)
    return PaginatedResponse(
        items=enriched,
        total=total, page=page, page_size=page_size,
    )


@router.post("", response_model=LeadResponse, status_code=status.HTTP_201_CREATED)
async def create_lead(actor: CurrentActor, session: DbSession, payload: LeadCreate) -> LeadResponse:
    svc = LeadService(session, actor)
    lead = await svc.create(
        subject=payload.subject,
        source_channel=payload.source_channel,
        source_sub_channel=payload.source_sub_channel,
        region_id=payload.region_id,
        account_id=payload.account_id,
        primary_contact_id=payload.primary_contact_id,
        estimated_value=payload.estimated_value,
        currency=payload.currency,
        contact_first_name=payload.contact_first_name,
        contact_last_name=payload.contact_last_name,
        contact_email=payload.contact_email,
        contact_phone=payload.contact_phone,
        contact_title=payload.contact_title,
        company_name=payload.company_name,
        company_website=payload.company_website,
        company_industry_type_id=payload.company_industry_type_id,
        company_employee_count=payload.company_employee_count,
        company_city=payload.company_city,
        company_country=payload.company_country,
        description=payload.description,
        # Qualification ticked on the create form. Role-enforced in the service.
        mql_approved=payload.mql_approved,
        mql_score=payload.mql_score,
        sql_approved=payload.sql_approved,
    )
    # Research the new lead when the org has it switched on. Inside the same
    # request transaction, and never able to fail the create.
    try:
        from src.services.research_service import ResearchService

        async with session.begin_nested():
            await ResearchService(session, actor).on_lead_created(lead)
    except Exception as exc:
        log.warning("research.on_lead_created_failed", error=str(exc))
    enriched = await _resolve_display_fields(session, [lead], actor.org_id)
    return enriched[0]


@router.get("/{lead_id}", response_model=LeadResponse)
async def get_lead(actor: CurrentActor, session: DbSession, lead_id: uuid.UUID) -> LeadResponse:
    svc = LeadService(session, actor)
    return await _to_response_enriched(session, await svc.get(lead_id))


@router.delete("/{lead_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_lead(actor: CurrentActor, session: DbSession, lead_id: uuid.UUID) -> None:
    """Admin delete (soft). org_admin / super_admin only — enforced in the
    service, which raises 403 for other roles."""
    svc = LeadService(session, actor)
    await svc.delete(lead_id)


@router.get("/{lead_id}/removal-preview")
async def preview_converted_removal(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID
) -> dict[str, Any]:
    """What removing this converted lead would take with it, and what would block
    it. Feeds the confirm dialog: a cascade whose shape the admin cannot see is
    one they cannot meaningfully consent to."""
    return await LeadService(session, actor).preview_converted_removal(lead_id)


class RemoveConvertedBody(BaseModel):
    """Which records the admin means to remove.

    Explicit rather than defaulted-to-cascade: "delete the lead" and "delete the
    lead and the deal it became" are different intentions with different revenue
    consequences, and the caller must say which.
    """

    scope: Literal["lead_only", "lead_and_opportunity"] = "lead_and_opportunity"


@router.post("/{lead_id}/remove-converted")
async def remove_converted_lead(
    actor: CurrentActor,
    session: DbSession,
    lead_id: uuid.UUID,
    body: RemoveConvertedBody | None = None,
) -> dict[str, Any]:
    """Remove an already-converted lead AND the opportunity it became.

    The normal DELETE cannot reach a converted lead — conversion already
    soft-deleted it, so that path returns "Lead not found" while the row is still
    listed as pipeline history. Manager+; soft and audited on both records, so the
    recycle bin can restore them. Refused when the opportunity carries an executed
    contract or recorded actuals.
    """
    return await LeadService(session, actor).remove_converted(
        lead_id, scope=(body.scope if body else "lead_and_opportunity")
    )


@router.post("/bulk-delete", response_model=BulkOperationResponse)
async def bulk_delete_leads(
    actor: CurrentActor, session: DbSession, payload: BulkIdsRequest
) -> BulkOperationResponse:
    """Soft-delete up to 200 leads (recoverable). Admin in service."""
    svc = LeadService(session, actor)
    return BulkOperationResponse(affected=await svc.bulk_soft_delete(list(payload.ids)))


@router.post("/bulk-restore", response_model=BulkOperationResponse)
async def bulk_restore_leads(
    actor: CurrentActor, session: DbSession, payload: BulkIdsRequest
) -> BulkOperationResponse:
    """Undo a bulk-delete — restore soft-deleted leads. Admin."""
    svc = LeadService(session, actor)
    return BulkOperationResponse(affected=await svc.bulk_restore(list(payload.ids)))


@router.patch("/{lead_id}", response_model=LeadResponse)
async def update_lead(
    actor: CurrentActor,
    session: DbSession,
    lead_id: uuid.UUID,
    payload: LeadUpdate,
) -> LeadResponse:
    """Patch lead attributes — Slice B of the Sales redesign.

    PATCH semantics: every field is optional, only present fields are
    changed. Owner-locked at the service layer (the owner can edit; any
    other rep must be sales_manager+). Audit-logged with prior/new values.
    """
    svc = LeadService(session, actor)
    lead = await svc.update(
        lead_id,
        subject=payload.subject,
        source_channel=payload.source_channel,
        source_sub_channel=payload.source_sub_channel,
        account_id=payload.account_id,
        region_id=payload.region_id,
        # PATCH means "change only what was sent", and for a NULLABLE field
        # that requires telling an omitted key apart from an explicit null.
        # `payload.primary_contact_id` is None in both cases; `model_fields_set`
        # is the only thing that knows which happened. Without this the service
        # can never be asked to CLEAR the contact — which is exactly what the
        # detail panel's picker was trying to do when it sent null.
        **(
            {"primary_contact_id": payload.primary_contact_id}
            if "primary_contact_id" in payload.model_fields_set
            else {}
        ),
        estimated_value=payload.estimated_value,
        currency=payload.currency,
        contact_first_name=payload.contact_first_name,
        contact_last_name=payload.contact_last_name,
        contact_email=payload.contact_email,
        contact_phone=payload.contact_phone,
        contact_title=payload.contact_title,
        company_name=payload.company_name,
        **{
            f: getattr(payload, f)
            for f in (
                "company_website", "company_industry_type_id",
                "company_employee_count", "company_city", "company_country",
            )
            if f in payload.model_fields_set
        },
        description=payload.description,
    )
    return await _to_response_enriched(session, lead)


@router.patch("/{lead_id}/bant", response_model=LeadResponse)
async def update_bant(
    actor: CurrentActor,
    session: DbSession,
    lead_id: uuid.UUID,
    payload: LeadBantUpdate,
) -> LeadResponse:
    """Merge advisory BANT checklist updates onto a lead.

    Advisory only — the formal qualification gate remains the SQL approval.
    Owner-locked at the service layer (manager+ can override).
    """
    svc = LeadService(session, actor)
    lead = await svc.set_bant(
        lead_id,
        payload.model_dump(exclude_none=True),
    )
    return await _to_response_enriched(session, lead)


@router.post("/{lead_id}/mql/approve", response_model=LeadResponse)
async def mql_approve(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, body: MqlApproveRequest
) -> LeadResponse:
    svc = LeadService(session, actor)
    return await _to_response_enriched(
        session,
        await svc.mql_approve(lead_id, score=body.score, rationale=body.rationale),
    )


@router.post("/{lead_id}/mql/reject", response_model=LeadResponse)
async def mql_reject(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, body: MqlRejectRequest
) -> LeadResponse:
    svc = LeadService(session, actor)
    return await _to_response_enriched(session, await svc.mql_reject(lead_id, reason=body.reason))


@router.post("/{lead_id}/score", response_model=LeadResponse)
async def set_mql_score(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, body: LeadScoreRequest
) -> LeadResponse:
    """Set/update the MQL score outside the approve moment (advisory — does not
    approve the gate). `agent_recommended` records the AGT-03 suggestion."""
    svc = LeadService(session, actor)
    return await _to_response_enriched(
        session,
        await svc.set_mql_score(lead_id, score=body.mql_score, agent_recommended=body.agent_recommended),
    )


@router.post("/{lead_id}/sql/approve", response_model=LeadResponse)
async def sql_approve(
    actor: CurrentActor,
    session: DbSession,
    lead_id: uuid.UUID,
    body: SqlActionRequest | None = None,
) -> LeadResponse:
    """SQL approve — V&R FR-Q-03 calls for a rationale to be recorded.

    Body is optional (legacy callers pass none) — when provided, the
    `reason` field is captured in the audit row as `rationale`.
    """
    svc = LeadService(session, actor)
    rationale = body.reason if body else None
    bant_override = body.bant_override if body else False
    return await _to_response_enriched(
        session,
        await svc.sql_approve(lead_id, rationale=rationale, bant_override=bant_override),
    )


@router.post("/{lead_id}/sql/reject", response_model=LeadResponse)
async def sql_reject(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, body: SqlActionRequest
) -> LeadResponse:
    svc = LeadService(session, actor)
    return await _to_response_enriched(session, await svc.sql_reject(lead_id, reason=body.reason))


@router.post("/{lead_id}/reopen", response_model=LeadResponse)
async def reopen_lead(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, body: LeadReopenRequest
) -> LeadResponse:
    """Re-open a disqualified lead — the correction for a mistaken rejection.

    Manager+ with a reason; windowed and audited in the service. Not RD's recycle
    (a deliberate park with wake conditions), which stays unbuilt.
    """
    svc = LeadService(session, actor)
    return await _to_response_enriched(session, await svc.reopen_lead(lead_id, reason=body.reason))


@router.post("/{lead_id}/promise", response_model=LeadResponse)
async def set_promise(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, body: PromiseRequest
) -> LeadResponse:
    svc = LeadService(session, actor)
    return await _to_response_enriched(session, await svc.set_promise(lead_id, body.has_promise))


@router.post("/{lead_id}/save-contact", response_model=LeadResponse)
async def save_captured_contact(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID
) -> LeadResponse:
    """Materialize the lead's captured (typed) person as a real Contact on the
    lead's account and link it. Only valid once the lead has an account (a
    net-new/typed-company lead materializes on convert instead)."""
    svc = LeadService(session, actor)
    return await _to_response_enriched(session, await svc.save_captured_contact(lead_id))


@router.post("/{lead_id}/close-without-conversion", response_model=LeadResponse)
async def close_lead(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, body: CloseLeadRequest
) -> LeadResponse:
    svc = LeadService(session, actor)
    return await _to_response_enriched(session, await svc.close_without_conversion(lead_id, body.reason))


@router.post("/{lead_id}/reassign", response_model=LeadResponse)
async def reassign(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, body: ReassignRequest
) -> LeadResponse:
    svc = LeadService(session, actor)
    return await _to_response_enriched(session, await svc.reassign(lead_id, body.new_owner_user_id))


@router.post("/{lead_id}/status", response_model=LeadResponse)
async def change_status(
    actor: CurrentActor,
    session: DbSession,
    lead_id: uuid.UUID,
    body: ChangeStatusRequest,
) -> LeadResponse:
    """Manual lead-status change (V&R Option C).

    Accepts only in-flight statuses (new / attempting_contact / engaged).
    Terminal states (qualified / converted / disqualified) must use the
    dedicated endpoints (sql/approve, convert, sql/reject) which carry the
    correct side effects. Any lead-write role can move forward, regardless
    of ownership; manager+ can also move backward (a correction). See
    LeadService.change_status for the full rationale. Audit-logged with
    prior/new + optional reason.
    """
    svc = LeadService(session, actor)
    return await _to_response_enriched(
        session,
        await svc.change_status(lead_id, new_status=body.new_status, reason=body.reason),
    )


@router.post("/{lead_id}/convert", response_model=OpportunityResponse, status_code=status.HTTP_201_CREATED)
async def convert_lead(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, body: ConvertLeadRequest
) -> OpportunityResponse:
    """Convert a SQL-approved lead into a Qualifying opportunity.

    Slice B.1: when the lead has no `account_id`, the caller may pass
    `auto_account_name` so the service auto-creates a stub Account in the
    lead's region (with dedup-check). Without either, the service raises
    Validation → 422 so the UI can prompt the user inline.
    """
    opp_svc = OpportunityService(session, actor)
    kwargs: dict = dict(
        lead_id=lead_id,
        name=body.name,
        service_offering_id=body.service_offering_id,
        additional_service_offering_ids=body.additional_service_offering_ids,
        tcv_currency=body.tcv_currency,
        tcv_amount=body.tcv_amount,
        expected_close_date=body.expected_close_date,
        engagement_type=body.engagement_type,
        rfp_flag=body.rfp_flag,
        poc_required=body.poc_required,
        heat=body.heat,
        probability_pct=body.probability_pct,
        has_promise=body.has_promise,
    )
    if body.auto_account_name:
        kwargs["auto_account_name"] = body.auto_account_name
    # Only passed when present. `convert_lead` refuses a lead with no notes and
    # none supplied, and ignores these when the lead already has its own.
    if body.lead_notes:
        kwargs["lead_notes"] = body.lead_notes
    opp = await opp_svc.convert_lead(**kwargs)
    return OpportunityResponse.model_validate(opp, from_attributes=True)
