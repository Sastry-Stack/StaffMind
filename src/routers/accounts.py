"""Account routes — Phase 0 skeleton with dedup. Spec: §04.2.

Pass-2 FIX (FM-026 / FM-027): list endpoint now batch-resolves
`contacts_count`, `open_opportunities`, `total_open_tcv`, `last_activity_at`,
and `region_name` so the Accounts UI no longer needs to enrich from
baseDemoAccounts by name match.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from decimal import Decimal
from typing import Annotated

import structlog
from fastapi import APIRouter, Query, status
from sqlalchemy import func, select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import Validation
from src.models.account import Account, AccountStatus
from src.models.activity_transcript import Activity
from src.models.contact import Contact
from src.models.opportunity import Opportunity
from src.models.region import Region
from src.models.requirement import Requirement, RequirementPosition
from src.routers._filters import MONEY_MAX_18_2, parse_csv_enum, parse_csv_str, parse_csv_uuid
from src.schemas.account import (
    AccountCreate,
    AccountDedupResponse,
    AccountResponse,
    AccountUpdate,
)
from src.schemas.common import BulkIdsRequest, BulkOperationResponse, PaginatedResponse
from src.schemas.lead import ReassignRequest
from src.services.account_service import AccountService
from src.services.industry_type_resolver import industry_names

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/accounts", tags=["accounts"])


async def _resolve_aggregates(
    session, accounts: Iterable[Account], org_id: uuid.UUID
) -> dict[uuid.UUID, dict]:
    """Batch-resolve per-account aggregates.

    Three small grouped queries (contacts, open opps, last activity) +
    one region name lookup. No N+1.
    """
    accounts = list(accounts)
    if not accounts:
        return {}
    acct_ids = [a.id for a in accounts]

    # contacts_count
    contact_rows = (
        await session.execute(
            select(Contact.account_id, func.count(Contact.id))
            .where(Contact.account_id.in_(acct_ids))
            .where(Contact.is_deleted.is_(False))
            .group_by(Contact.account_id)
        )
    ).all()
    contact_counts = {r[0]: int(r[1]) for r in contact_rows}

    # open_opportunities + total_open_tcv (close_outcome IS NULL)
    opp_rows = (
        await session.execute(
            select(
                Opportunity.account_id,
                func.count(Opportunity.id),
                func.coalesce(func.sum(Opportunity.tcv_amount), 0),
            )
            .where(Opportunity.account_id.in_(acct_ids))
            .where(Opportunity.is_deleted.is_(False))
            .where(Opportunity.close_outcome.is_(None))
            .group_by(Opportunity.account_id)
        )
    ).all()
    opp_open_map = {r[0]: (int(r[1]), Decimal(r[2] or 0)) for r in opp_rows}

    # won/lost counts (2026-08-04 — an account's closed history is part of
    # its story; post-D365-import most books are closed deals).
    closed_rows = (
        await session.execute(
            select(
                Opportunity.account_id,
                Opportunity.close_outcome,
                func.count(Opportunity.id),
            )
            .where(Opportunity.account_id.in_(acct_ids))
            .where(Opportunity.is_deleted.is_(False))
            .where(Opportunity.close_outcome.is_not(None))
            .group_by(Opportunity.account_id, Opportunity.close_outcome)
        )
    ).all()
    won_map: dict[uuid.UUID, int] = {}
    lost_map: dict[uuid.UUID, int] = {}
    for acct_id, outcome, cnt in closed_rows:
        key = outcome.value if hasattr(outcome, "value") else str(outcome)
        (won_map if key == "won" else lost_map)[acct_id] = int(cnt)

    # last activity per account
    last_act_rows = (
        await session.execute(
            select(Activity.account_id, func.max(Activity.occurred_at))
            .where(Activity.account_id.in_(acct_ids))
            .group_by(Activity.account_id)
        )
    ).all()
    last_act_map = {r[0]: r[1] for r in last_act_rows if r[0] is not None}

    # region names
    region_ids = {a.region_id for a in accounts if a.region_id}
    region_names: dict[uuid.UUID, str] = {}
    if region_ids:
        region_rows = (
            await session.execute(
                select(Region.id, Region.name)
                .where(Region.org_id == org_id)
                .where(Region.id.in_(region_ids))
            )
        ).all()
        region_names = {r[0]: r[1] for r in region_rows}

    # industry type names (UAT fix 2026-08-25) — batch, no N+1, via the ONE
    # shared resolver. `industry` on AccountResponse stays the RESOLVED NAME
    # (not the FK) so every existing reader (grid, export) needs no change.
    industry_name_map = await industry_names(session, (a.industry_type_id for a in accounts))

    # parent-account names (0044) — batch, no N+1.
    parent_ids = {a.parent_account_id for a in accounts if a.parent_account_id}
    parent_names: dict[uuid.UUID, str] = {}
    if parent_ids:
        parent_rows = (
            await session.execute(
                select(Account.id, Account.name).where(Account.id.in_(parent_ids))
            )
        ).all()
        parent_names = {r[0]: r[1] for r in parent_rows}

    # primary-contact names (0044) — batch, no N+1.
    pc_ids = {a.primary_contact_id for a in accounts if a.primary_contact_id}
    pc_names: dict[uuid.UUID, str] = {}
    if pc_ids:
        pc_rows = (
            await session.execute(
                select(Contact.id, Contact.first_name, Contact.last_name)
                .where(Contact.id.in_(pc_ids))
            )
        ).all()
        # `or ''` since 0075: a NULL name would render as "None Smith".
        pc_names = {
            r[0]: f"{r[1] or ''} {r[2] or ''}".strip() or "Contact"
            for r in pc_rows
        }

    # Staffing (0098): open requirements + positions won per account. Division-
    # scoped like every other read here, so a Services account simply has none.
    req_rows = (
        await session.execute(
            select(
                Requirement.account_id,
                func.count(func.distinct(Requirement.id)).filter(Requirement.status == "open"),
                func.count(RequirementPosition.id).filter(RequirementPosition.outcome == "won"),
            )
            .select_from(Requirement)
            .outerjoin(RequirementPosition, RequirementPosition.requirement_id == Requirement.id)
            .where(Requirement.org_id == org_id)
            .where(Requirement.account_id.in_(acct_ids))
            .where(Requirement.is_deleted.is_(False))
            .group_by(Requirement.account_id)
        )
    ).all()
    req_map = {r[0]: (int(r[1] or 0), int(r[2] or 0)) for r in req_rows}

    out: dict[uuid.UUID, dict] = {}
    for a in accounts:
        open_cnt, open_tcv = opp_open_map.get(a.id, (0, Decimal("0")))
        last_at = last_act_map.get(a.id)
        out[a.id] = {
            "contacts_count": contact_counts.get(a.id, 0),
            "open_opportunities": open_cnt,
            "won_opportunities": won_map.get(a.id, 0),
            "lost_opportunities": lost_map.get(a.id, 0),
            "total_open_tcv": str(open_tcv),
            "last_activity_at": last_at.isoformat() if last_at else None,
            "region_name": region_names.get(a.region_id),
            "industry_name": industry_name_map.get(a.industry_type_id) if a.industry_type_id else None,
            "parent_account_name": parent_names.get(a.parent_account_id),
            "primary_contact_name": pc_names.get(a.primary_contact_id),
            "open_requirements": req_map.get(a.id, (0, 0))[0],
            "positions_won": req_map.get(a.id, (0, 0))[1],
        }
    return out


def _to_response(a, aggregates: dict | None = None) -> AccountResponse:  # type: ignore[no-untyped-def]
    agg = aggregates or {}
    return AccountResponse(
        id=a.id,
        name=a.name,
        normalized_name=a.normalized_name,
        domain=a.domain,
        country=a.country,
        region_id=a.region_id,
        industry=agg.get("industry_name"),
        industry_type_id=a.industry_type_id,
        account_status=a.account_status.value if hasattr(a.account_status, "value") else str(a.account_status),
        is_sister_company=a.is_sister_company,
        owner_user_id=a.owner_user_id,
        revenue_band=a.revenue_band.value if hasattr(a.revenue_band, "value") else (a.revenue_band or None),
        region_name=agg.get("region_name"),
        contacts_count=agg.get("contacts_count", 0),
        open_opportunities=agg.get("open_opportunities", 0),
        won_opportunities=agg.get("won_opportunities", 0),
        lost_opportunities=agg.get("lost_opportunities", 0),
        total_open_tcv=agg.get("total_open_tcv", "0"),
        last_activity_at=agg.get("last_activity_at"),
        created_at=a.created_at.isoformat() if getattr(a, "created_at", None) else None,
        # Account fundamentals (0044).
        website=a.website,
        phone=a.phone,
        ownership=a.ownership,
        employee_count=a.employee_count,
        public_revenue_usd=str(a.public_revenue_usd) if a.public_revenue_usd is not None else None,
        address_street1=a.address_street1,
        address_street2=a.address_street2,
        address_city=a.address_city,
        address_state=a.address_state,
        address_postal_code=a.address_postal_code,
        description=a.description,
        parent_account_id=a.parent_account_id,
        parent_account_name=agg.get("parent_account_name"),
        primary_contact_id=a.primary_contact_id,
        primary_contact_name=agg.get("primary_contact_name"),
        division=getattr(a, "division", None) or "services",
        agreement_status=a.agreement_status,
        agreement_date=a.agreement_date,
        agreement_end_date=a.agreement_end_date,
        open_requirements=agg.get("open_requirements", 0),
        positions_won=agg.get("positions_won", 0),
    )


@router.get("", response_model=PaginatedResponse[AccountResponse])
async def list_accounts(
    actor: CurrentActor,
    session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    q: Annotated[str | None, Query()] = None,
    account_status: Annotated[str | None, Query(alias="status", description="One value or comma-list.")] = None,
    owner_user_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    region_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    sort: Annotated[str | None, Query(description="name|created|updated|status")] = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
    date_from: Annotated[str | None, Query(description="created_at >= (yyyy-mm-dd)")] = None,
    date_to: Annotated[str | None, Query(description="created_at <= (yyyy-mm-dd)")] = None,
    revenue_min: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_18_2,
        description="Public revenue (USD) at least this much (INCLUSIVE). "
                    "Accounts with no revenue on file are excluded.")] = None,
    revenue_max: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_18_2,
        description="Public revenue (USD) at most this much (INCLUSIVE).")] = None,
    name_contains: Annotated[str | None, Query(
        max_length=200, description="NAME contains this text (case-insensitive).")] = None,
    account_id: Annotated[str | None, Query(
        alias="id",
        description="One value or comma-list of account ids.")] = None,
    industry_type_id: Annotated[str | None, Query(
        description="One value or comma-list of industry ids.")] = None,
    agreement_status: Annotated[str | None, Query(
        description="Staffing: none | msa_signed (comma-list).")] = None,
    dormant_days: Annotated[int | None, Query(
        ge=1, le=3650, description="Staffing: no activity in this many days.")] = None,
    has_agreement: Annotated[bool, Query(description="Staffing: MSA active or expiring.")] = False,
    has_open_leads: Annotated[bool, Query(description="Staffing: has an open lead.")] = False,
    has_leads: Annotated[bool, Query(description="Staffing: has a lead, any status.")] = False,
    has_open_requirements: Annotated[bool, Query(
        description="Staffing: has an open requirement.")] = False,
) -> PaginatedResponse[AccountResponse]:
    svc = AccountService(session, actor)
    items, total = await svc.list(
        q=q,
        status=parse_csv_enum(account_status, AccountStatus, "status"),
        owner_user_id=parse_csv_uuid(owner_user_id, "owner_user_id"),
        region_id=parse_csv_uuid(region_id, "region_id"),
        sort=sort, order=order,
        date_from=date_from, date_to=date_to,
        revenue_min=revenue_min, revenue_max=revenue_max,
        name_contains=name_contains,
        account_id=parse_csv_uuid(account_id, "id"),
        industry_type_id=parse_csv_uuid(industry_type_id, "industry_type_id"),
        agreement_status=parse_csv_str(agreement_status),
        dormant_days=dormant_days,
        has_agreement=has_agreement, has_open_leads=has_open_leads, has_leads=has_leads,
        has_open_requirements=has_open_requirements,
        limit=page_size, offset=(page - 1) * page_size,
    )
    aggregates = await _resolve_aggregates(session, items, actor.org_id)
    return PaginatedResponse(
        items=[_to_response(a, aggregates.get(a.id)) for a in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/dedup-check", response_model=AccountDedupResponse)
async def dedup_check(
    actor: CurrentActor,
    session: DbSession,
    name: Annotated[str, Query(min_length=1)],
) -> AccountDedupResponse:
    svc = AccountService(session, actor)
    candidates = await svc.dedup_check(name)
    return AccountDedupResponse(candidates=candidates)


@router.post("", response_model=AccountResponse, status_code=status.HTTP_201_CREATED)
async def create_account(
    actor: CurrentActor,
    session: DbSession,
    payload: AccountCreate,
) -> AccountResponse:
    # A PERSON creating an account names its territory. The field is optional
    # on the schema only so the IMPORTER can leave it blank (0077) — that path
    # meets a Dynamics export with no Region column, this one meets somebody
    # with a form in front of them who knows the answer.
    #
    # Checked here rather than in the service because the service is the
    # import path's door too, and refusing there would refuse both.
    if payload.region_id is None:
        raise Validation(
            "Pick a region for this account.",
            details={"field": "region_id"},
        )
    svc = AccountService(session, actor)
    account = await svc.create(payload)
    # Research the new account when the org has it switched on. Inside the same
    # request transaction, and never able to fail the create.
    try:
        from src.services.research_service import ResearchService

        async with session.begin_nested():
            await ResearchService(session, actor).on_account_created(account)
    except Exception as exc:
        log.warning("research.on_account_created_failed", error=str(exc))
    aggregates = await _resolve_aggregates(session, [account], actor.org_id)
    return _to_response(account, aggregates.get(account.id))


@router.get("/{account_id}", response_model=AccountResponse)
async def get_account(
    actor: CurrentActor, session: DbSession, account_id: uuid.UUID
) -> AccountResponse:
    svc = AccountService(session, actor)
    account = await svc.get(account_id)
    aggregates = await _resolve_aggregates(session, [account], actor.org_id)
    return _to_response(account, aggregates.get(account.id))


@router.get("/{account_id}/intelligence")
async def get_account_intelligence(
    actor: CurrentActor, session: DbSession, account_id: uuid.UUID
) -> dict:
    """The market intelligence a previous approved enrichment run left behind.

    Read-only. Iron Rule 4 rides `AccountService.get` — a cross-org or
    out-of-scope account is a 404 before this reads anything.

    An account with no row is an HONEST ABSENCE, not an error: it means nobody
    has run enrichment (or the run found nothing). The response says so with
    `captured_at: null` and empty lists, so the UI can render "not researched
    yet" rather than an empty panel that looks like a failure.
    """
    from sqlalchemy import select as _select

    from src.models.account_intelligence import AccountIntelligence

    account = await AccountService(session, actor).get(account_id)
    row = (
        await session.execute(
            _select(AccountIntelligence)
            .where(AccountIntelligence.org_id == actor.org_id)
            .where(AccountIntelligence.account_id == account.id)
        )
    ).scalar_one_or_none()
    if row is None:
        return {
            "account_id": str(account.id),
            "captured_at": None,
            "decision_makers": [],
            "recent_news": [],
            "sources": [],
            "web_search_used": False,
            "source_agent": None,
        }
    return {
        "account_id": str(account.id),
        "captured_at": row.captured_at.isoformat() if row.captured_at else None,
        "decision_makers": row.decision_makers or [],
        "recent_news": row.recent_news or [],
        "sources": row.sources or [],
        # Surfaced, never hidden: a run that fell back to training data is a
        # weaker claim than one that searched, and the reader decides.
        "web_search_used": bool(row.web_search_used),
        "source_agent": row.source_agent,
    }


@router.patch("/{account_id}", response_model=AccountResponse)
async def update_account(
    actor: CurrentActor,
    session: DbSession,
    account_id: uuid.UUID,
    payload: AccountUpdate,
) -> AccountResponse:
    """Partial update of an account. Only fields present on the body are
    written; the others stay as-is. Renames re-run the dedup exact-match
    check and 409 on collision. Iron Rule 4 inherited via the service."""
    svc = AccountService(session, actor)
    account = await svc.update(account_id, payload)
    aggregates = await _resolve_aggregates(session, [account], actor.org_id)
    return _to_response(account, aggregates.get(account.id))


@router.post("/{account_id}/reassign", response_model=AccountResponse)
async def reassign_account(
    actor: CurrentActor,
    session: DbSession,
    account_id: uuid.UUID,
    body: ReassignRequest,
) -> AccountResponse:
    """Change the account's owner. Manager+/admin; audited; the new owner
    must be an active user in this org (shared guard)."""
    svc = AccountService(session, actor)
    account = await svc.reassign(account_id, body.new_owner_user_id)
    aggregates = await _resolve_aggregates(session, [account], actor.org_id)
    return _to_response(account, aggregates.get(account.id))


# CRUD lifecycle (soft-delete-only standard) — deactivate/reactivate are
# reversible status flips; delete is a soft-delete (recoverable). All audited +
# RBAC-gated in the service.
@router.post("/{account_id}/deactivate", response_model=AccountResponse)
async def deactivate_account(
    actor: CurrentActor, session: DbSession, account_id: uuid.UUID
) -> AccountResponse:
    svc = AccountService(session, actor)
    account = await svc.set_active(account_id, active=False)
    aggregates = await _resolve_aggregates(session, [account], actor.org_id)
    return _to_response(account, aggregates.get(account.id))


@router.post("/{account_id}/reactivate", response_model=AccountResponse)
async def reactivate_account(
    actor: CurrentActor, session: DbSession, account_id: uuid.UUID
) -> AccountResponse:
    svc = AccountService(session, actor)
    account = await svc.set_active(account_id, active=True)
    aggregates = await _resolve_aggregates(session, [account], actor.org_id)
    return _to_response(account, aggregates.get(account.id))


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_account(
    actor: CurrentActor, session: DbSession, account_id: uuid.UUID
) -> None:
    """Soft-delete (recoverable) — no hard delete. Manager+ only."""
    svc = AccountService(session, actor)
    await svc.soft_delete(account_id)


@router.post("/bulk-delete", response_model=BulkOperationResponse)
async def bulk_delete_accounts(
    actor: CurrentActor, session: DbSession, payload: BulkIdsRequest
) -> BulkOperationResponse:
    """Soft-delete up to 200 accounts (recoverable). Manager+ in service."""
    svc = AccountService(session, actor)
    return BulkOperationResponse(affected=await svc.bulk_soft_delete(list(payload.ids)))


@router.post("/bulk-restore", response_model=BulkOperationResponse)
async def bulk_restore_accounts(
    actor: CurrentActor, session: DbSession, payload: BulkIdsRequest
) -> BulkOperationResponse:
    """Undo a bulk-delete — restore soft-deleted accounts. Manager+."""
    svc = AccountService(session, actor)
    return BulkOperationResponse(affected=await svc.bulk_restore(list(payload.ids)))
