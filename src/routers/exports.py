"""Export router — CSV / XLSX / PDF downloads.

Two families of export live here:

1. **The canonical reports** (FR-R-11, V&R §8.12) — `pipeline`, `win_loss`,
   `aging`, `goal_rollup`, `multi_currency_rollup`. Gathered inside
   `ExportService`.

2. **Filtered list + attainment exports** (FR-R-11 / FR-B-04, 005 §206 "any
   list/drill exports what it shows — scoped, audited") — accounts, contacts,
   leads, opportunities and Revenue Attainment. These are gathered HERE, by
   calling the very same list route functions the grids call, page by page,
   with the identical filter arguments.

   That indirection is the whole point (rule 12 — no parallel implementations):
   a second query builder for exports would drift from the list the moment
   anyone touched a filter, and the resolved display names the grid shows
   (`account_name`, `owner_name`, `region_name`, `days_in_stage`) are produced
   by those route helpers — a service-layer export would emit raw UUIDs
   instead. Reusing the route function means filter parity, column parity and
   Iron-Rule-4 scope parity are structural, not maintained by hand.

Every download is rendered and audited by `ExportService.render` (R-12 —
per-download audit for the insider-exfiltration control) and rate-limited
below.

Spec: docs/05-spec/FR-R-11.md, V&R §8.12.
"""

from __future__ import annotations

import io
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import Validation
from src.core.rate_limit import rate_limit_per_actor
from src.routers._filters import MONEY_MAX_14_2, MONEY_MAX_18_2
from src.services.base import ActorContext
from src.services.export_rules import (
    ATTAINMENT_AXES,
    ATTAINMENT_BANDS,
    ATTAINMENT_SORT_KEYS,
    EXPORT_PAGE_SIZE,
    MAX_EXPORT_ROWS,
    filter_attainment_rows,
    select_columns,
    shape_rows,
)
from src.services.export_service import ExportService

# FR-R-11 — entry point.
#
# R-12 (insider threat: "sales rep exfiltrates contact list before leaving").
# A whole-book export is the single most expensive GET in the app and the most
# valuable thing to steal, so the route is throttled per client IP on top of
# the per-download audit row. Generous enough that no honest user meets it —
# a rep exporting each of five lists twice is fine; a scripted sweep is not.
_export_throttle = rate_limit_per_actor("exports", limit=30, window_seconds=60)

router = APIRouter(
    prefix="/api/v1/exports",
    tags=["exports"],
    dependencies=[Depends(_export_throttle)],
)

_VALID_FORMATS = {"csv", "xlsx", "pdf"}

_CONTENT_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    ),
    "pdf": "application/pdf",
}


def _check_format(fmt: str) -> str:
    fmt_norm = fmt.lower()
    if fmt_norm not in _VALID_FORMATS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format {fmt!r}. Supported: {sorted(_VALID_FORMATS)}",
        )
    return fmt_norm


def _stream(payload: bytes, dataset: str, fmt: str) -> StreamingResponse:
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    filename = f"{dataset}-{ts}.{fmt}"
    return StreamingResponse(
        io.BytesIO(payload),
        media_type=_CONTENT_TYPES[fmt],
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _parse_columns(raw: str | None) -> list[str] | None:
    """The grid sends the response fields of the columns it currently shows
    (FR-B-04). Comma-list, same convention as every other multi-value param."""
    if not raw:
        return None
    out = [p.strip() for p in raw.split(",") if p.strip()]
    return out or None


async def _drain(call: Any, dataset: str) -> list[dict[str, Any]]:
    """Page through a list route function until every matching row is held.

    Never a silent truncation: past `MAX_EXPORT_ROWS` the export is REFUSED
    with a message naming the ceiling, so nobody opens a 50,000-row file
    believing it is the whole book. The check runs on the first page's `total`
    so an oversized request costs one query, not fifty. Stops on a short page
    too, so a wrong `total` cannot spin this forever.
    """
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        result = await call(page=page, page_size=EXPORT_PAGE_SIZE)
        # Services list routes answer with a response MODEL; the Staffing ones
        # answer with a plain dict. Both are "the list route" for the purpose
        # of this law — the point is that an export calls the same function
        # the grid calls, not that the two halves of the product happen to
        # share a return type. Normalising here is what lets a Staffing list
        # be exported without giving it a second query builder.
        total = result["total"] if isinstance(result, dict) else result.total
        if total > MAX_EXPORT_ROWS:
            raise Validation(
                f"This export matches {total:,} {dataset} — more than "
                f"the {MAX_EXPORT_ROWS:,}-row limit for a single file. "
                f"Narrow the filter (date range, owner, status) and try again."
            )
        items = list(result["items"] if isinstance(result, dict) else result.items)
        rows.extend(i if isinstance(i, dict) else i.model_dump() for i in items)
        if len(items) < EXPORT_PAGE_SIZE or len(rows) >= total:
            break
        page += 1
    return rows


async def _render_entity(
    *,
    actor: ActorContext,
    session: AsyncSession,
    dataset: str,
    fmt: str,
    columns: str | None,
    rows: list[dict[str, Any]],
    filters: dict[str, Any],
) -> StreamingResponse:
    """Shared tail for every entity export: project columns, render, audit."""
    cols = select_columns(dataset, _parse_columns(columns))
    shaped, headers = shape_rows(rows, cols)
    payload = await ExportService(session, actor).render(
        dataset=dataset,
        fmt=fmt,
        headers=headers,
        rows=shaped,
        filters=filters,
    )
    return _stream(payload, dataset, fmt)


# ---------------------------------------------------------------------------
# Filtered list exports
#
# Declared BEFORE the `/{report_name}.{fmt}` catch-all — FastAPI matches routes
# in declaration order, and `accounts.csv` would otherwise be swallowed by it.
# ---------------------------------------------------------------------------


@router.get("/accounts.{fmt}")
async def export_accounts(
    actor: CurrentActor,
    session: DbSession,
    fmt: Annotated[str, Path(description="One of csv, xlsx, pdf")],
    q: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    owner_user_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    region_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    sort: Annotated[str | None, Query(description="name|created|updated|status")] = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
    date_from: Annotated[str | None, Query(description="created_at >= (yyyy-mm-dd)")] = None,
    date_to: Annotated[str | None, Query(description="created_at <= (yyyy-mm-dd)")] = None,
    revenue_min: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_18_2,
        description="Public revenue (USD) at least this much (INCLUSIVE).")] = None,
    revenue_max: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_18_2,
        description="Public revenue (USD) at most this much (INCLUSIVE).")] = None,
    name_contains: Annotated[str | None, Query(
        max_length=200, description="NAME contains this text.")] = None,
    account_id: Annotated[str | None, Query(
        alias="id", description="One value or comma-list of account ids.")] = None,
    industry_type_id: Annotated[str | None, Query(
        description="One value or comma-list of industry ids.")] = None,
    agreement_status: Annotated[str | None, Query(
        description="Staffing: none | msa_signed (comma-list).")] = None,
    dormant_days: Annotated[int | None, Query(
        ge=1, le=3650, description="Staffing: no activity in this many days.")] = None,
    has_agreement: Annotated[bool, Query()] = False,
    has_open_leads: Annotated[bool, Query()] = False,
    has_leads: Annotated[bool, Query()] = False,
    has_open_requirements: Annotated[bool, Query()] = False,
    columns: Annotated[str | None, Query(description="Comma-list of response fields to include.")] = None,
) -> StreamingResponse:
    """Export the accounts list exactly as filtered (FR-R-11 / FR-B-04)."""
    from src.routers.accounts import list_accounts

    fmt_norm = _check_format(fmt)
    filters = {
        "q": q, "status": status, "owner_user_id": owner_user_id,
        "region_id": region_id, "sort": sort, "order": order,
        "date_from": date_from, "date_to": date_to,
        "revenue_min": revenue_min, "revenue_max": revenue_max,
        "name_contains": name_contains,
        "id": account_id, "industry_type_id": industry_type_id,
        "agreement_status": agreement_status, "dormant_days": dormant_days,
        "has_agreement": has_agreement or None, "has_open_leads": has_open_leads or None,
        "has_leads": has_leads or None,
        "has_open_requirements": has_open_requirements or None,
    }
    rows = await _drain(
        lambda **p: list_accounts(
            actor, session, q=q, account_status=status,
            owner_user_id=owner_user_id, region_id=region_id,
            sort=sort, order=order, date_from=date_from, date_to=date_to,
            revenue_min=revenue_min, revenue_max=revenue_max,
            name_contains=name_contains, account_id=account_id,
            industry_type_id=industry_type_id, agreement_status=agreement_status,
            dormant_days=dormant_days, has_agreement=has_agreement,
            has_open_leads=has_open_leads, has_leads=has_leads,
            has_open_requirements=has_open_requirements, **p
        ),
        "accounts",
    )
    return await _render_entity(
        actor=actor, session=session, dataset="accounts", fmt=fmt_norm,
        columns=columns, rows=rows, filters=filters,
    )


@router.get("/contacts.{fmt}")
async def export_contacts(
    actor: CurrentActor,
    session: DbSession,
    fmt: Annotated[str, Path(description="One of csv, xlsx, pdf")],
    q: Annotated[str | None, Query()] = None,
    account_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    owner_user_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    sort: Annotated[str | None, Query(description="name|created|email|title|account")] = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
    date_from: Annotated[str | None, Query(description="created_at >= (yyyy-mm-dd)")] = None,
    date_to: Annotated[str | None, Query(description="created_at <= (yyyy-mm-dd)")] = None,
    name_contains: Annotated[str | None, Query(
        max_length=200, description="First or last NAME contains this text.")] = None,
    email_contains: Annotated[str | None, Query(
        max_length=200, description="EMAIL contains this text.")] = None,
    account_contains: Annotated[str | None, Query(
        max_length=200, description="ACCOUNT name contains this text.")] = None,
    is_hiring_manager: Annotated[bool | None, Query(
        description="Staffing: only hiring managers (true) or only others (false).")] = None,
    region_id: Annotated[str | None, Query(
        description="One value or comma-list. Matches the OWNING ACCOUNT's "
                    "region — a contact has none of its own.")] = None,
    contact_id: Annotated[str | None, Query(
        alias="id",
        description="One value or comma-list of contact ids.")] = None,
    columns: Annotated[str | None, Query(description="Comma-list of response fields to include.")] = None,
) -> StreamingResponse:
    """Export the contacts list exactly as filtered (FR-R-11 / FR-B-04)."""
    from src.routers.contacts import list_contacts

    fmt_norm = _check_format(fmt)
    filters = {
        "q": q, "account_id": account_id, "owner_user_id": owner_user_id,
        "sort": sort, "order": order, "date_from": date_from, "date_to": date_to,
        "name_contains": name_contains, "email_contains": email_contains,
        "account_contains": account_contains, "is_hiring_manager": is_hiring_manager,
        "region_id": region_id, "id": contact_id,
    }
    rows = await _drain(
        lambda **p: list_contacts(
            actor, session, q=q, account_id=account_id,
            owner_user_id=owner_user_id, sort=sort, order=order,
            date_from=date_from, date_to=date_to,
            name_contains=name_contains, email_contains=email_contains,
            account_contains=account_contains, is_hiring_manager=is_hiring_manager,
            region_id=region_id, contact_id=contact_id, **p
        ),
        "contacts",
    )
    return await _render_entity(
        actor=actor, session=session, dataset="contacts", fmt=fmt_norm,
        columns=columns, rows=rows, filters=filters,
    )


@router.get("/leads.{fmt}")
async def export_leads(
    actor: CurrentActor,
    session: DbSession,
    fmt: Annotated[str, Path(description="One of csv, xlsx, pdf")],
    q: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    mql_status: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    sql_status: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    has_promise: Annotated[bool | None, Query()] = None,
    owner_user_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    source_channel: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    include_terminal: Annotated[bool, Query(description="Include converted / disqualified leads.")] = False,
    sort: Annotated[str | None, Query(description="subject|created|status|value")] = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
    date_from: Annotated[str | None, Query(description="created_at >= (yyyy-mm-dd)")] = None,
    date_to: Annotated[str | None, Query(description="created_at <= (yyyy-mm-dd)")] = None,
    value_min: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_18_2,
        description="Estimated value at least this much (INCLUSIVE).")] = None,
    value_max: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_18_2,
        description="Estimated value at most this much (INCLUSIVE).")] = None,
    subject_contains: Annotated[str | None, Query(
        max_length=200, description="Lead SUBJECT contains this text.")] = None,
    account_contains: Annotated[str | None, Query(
        max_length=200, description="Company / account contains this text.")] = None,
    account_id: Annotated[str | None, Query(
        description="One value or comma-list of account ids. Existing-account "
                    "leads only - a net-new-company lead has no id.")] = None,
    region_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    primary_contact_id: Annotated[str | None, Query(
        description="The LINKED contact. One value or comma-list of ids.")] = None,
    contact_contains: Annotated[str | None, Query(
        max_length=200,
        description="The person on the lead, linked OR typed at capture.")] = None,
    columns: Annotated[str | None, Query(description="Comma-list of response fields to include.")] = None,
) -> StreamingResponse:
    """Export the leads list exactly as filtered (FR-R-11 / FR-B-04)."""
    from src.routers.leads import list_leads

    fmt_norm = _check_format(fmt)
    filters = {
        "q": q, "status": status, "mql_status": mql_status,
        "sql_status": sql_status, "has_promise": has_promise,
        "owner_user_id": owner_user_id, "source_channel": source_channel,
        "include_terminal": include_terminal, "sort": sort, "order": order,
        "date_from": date_from, "date_to": date_to,
        "value_min": value_min, "value_max": value_max,
        "subject_contains": subject_contains, "account_id": account_id,
        "account_contains": account_contains, "region_id": region_id,
        "primary_contact_id": primary_contact_id,
        "contact_contains": contact_contains,
    }
    rows = await _drain(
        lambda **p: list_leads(
            actor, session, q=q, status_=status, mql_status=mql_status,
            sql_status=sql_status, has_promise=has_promise,
            owner_user_id=owner_user_id, source_channel=source_channel,
            include_terminal=include_terminal, sort=sort, order=order,
            date_from=date_from, date_to=date_to,
            value_min=value_min, value_max=value_max,
            subject_contains=subject_contains, account_id=account_id, account_contains=account_contains,
            region_id=region_id,
            primary_contact_id=primary_contact_id,
            contact_contains=contact_contains,
            **p
        ),
        "leads",
    )
    return await _render_entity(
        actor=actor, session=session, dataset="leads", fmt=fmt_norm,
        columns=columns, rows=rows, filters=filters,
    )


@router.get("/requirements.{fmt}")
async def export_requirements(
    actor: CurrentActor,
    session: DbSession,
    fmt: Annotated[str, Path(description="One of csv, xlsx, pdf")],
    status: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    owner_user_id: Annotated[str | None, Query()] = None,
    staffing_type: Annotated[str | None, Query()] = None,
    account_id: Annotated[str | None, Query()] = None,
    lead_id: Annotated[str | None, Query()] = None,
    hiring_manager_contact_id: Annotated[uuid.UUID | None, Query()] = None,
    position_outcome: Annotated[str | None, Query(pattern="^(won|lost|open)$")] = None,
    stage: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    sort: Annotated[str | None, Query()] = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
    columns: Annotated[str | None, Query(description="Comma-list of response fields to include.")] = None,
) -> StreamingResponse:
    """Export the Staffing requirements list exactly as filtered.

    Calls the SAME router function the grid calls, page by page, with
    identical filter arguments — so filter parity, column parity and
    Iron-Rule-4 scope parity are structural rather than hand-maintained. That
    includes the recruiter's assignment scope: a recruiter exporting gets the
    roles they are on, because the list route is what decides that.
    """
    from src.routers.staffing import list_requirements

    fmt_norm = _check_format(fmt)
    filters = {
        "status": status, "owner_user_id": owner_user_id,
        "staffing_type": staffing_type, "account_id": account_id,
        "lead_id": lead_id,
        "hiring_manager_contact_id": str(hiring_manager_contact_id)
        if hiring_manager_contact_id
        else None,
        "position_outcome": position_outcome, "stage": stage,
        "q": q, "sort": sort, "order": order,
    }
    rows = await _drain(
        lambda **p: list_requirements(
            actor, session, status_=status, owner_user_id=owner_user_id,
            staffing_type=staffing_type, account_id=account_id, lead_id=lead_id,
            hiring_manager_contact_id=hiring_manager_contact_id,
            position_outcome=position_outcome, stage=stage, q=q, sort=sort, order=order,
            **p
        ),
        "requirements",
    )
    return await _render_entity(
        actor=actor, session=session, dataset="requirements", fmt=fmt_norm,
        columns=columns, rows=rows, filters=filters,
    )


@router.get("/opportunities.{fmt}")
async def export_opportunities(
    actor: CurrentActor,
    session: DbSession,
    fmt: Annotated[str, Path(description="One of csv, xlsx, pdf")],
    q: Annotated[str | None, Query(description="Keyword filter on name / opp id.")] = None,
    stage: Annotated[str | None, Query(description="One value or comma-list of open stages.")] = None,
    close_outcome: Annotated[str | None, Query(description="One value or comma-list of close outcomes.")] = None,
    heat: Annotated[str | None, Query(description="One value or comma-list of ratings.")] = None,
    engagement_type: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    region_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    account_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    owner_user_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    primary_contact_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    # Found by `tests/test_export_filter_parity.py` the day it was written, and
    # the same defect the four date windows had: `GET /opportunities` accepts
    # this, the grid's `toApiParams` SENDS it (it is how a Revenue Attainment
    # drill narrows to one offering), and `exportParams` is that same function
    # -- so the export was dropping it and the file held every offering's deals
    # while the screen showed one.
    service_offering_id: Annotated[
        str | None, Query(description="One value or comma-list.")] = None,
    has_promise: Annotated[bool | None, Query()] = None,
    open_only: Annotated[bool, Query(description="Exclude closed deals.")] = False,
    # The four date-window params below were MISSING from this route while
    # GET /opportunities accepted them and the grid sent them to both the fetch
    # and the export -- so a KPI-drill view ("Won this quarter") exported MORE
    # rows than the screen showed. An export is the list route rendered; a param
    # the list takes and the export drops is a silent parity break, not a
    # narrower export.
    close_date_from: Annotated[date | None, Query(
        description="Expected close on/after this date (half-open with close_date_to).")] = None,
    close_date_to: Annotated[date | None, Query(
        description="Expected close BEFORE this date (exclusive).")] = None,
    outcome_from: Annotated[datetime | None, Query(
        description="Decided (won/lost) on/after this instant.")] = None,
    outcome_to: Annotated[datetime | None, Query(
        description="Decided BEFORE this instant (exclusive).")] = None,
    tcv_min: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_14_2,
        description="Expected TCV at least this much (INCLUSIVE).")] = None,
    tcv_max: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_14_2,
        description="Expected TCV at most this much (INCLUSIVE).")] = None,
    prob_min: Annotated[int | None, Query(
        ge=0, le=100,
        description="Probability at least this percent (INCLUSIVE).")] = None,
    prob_max: Annotated[int | None, Query(
        ge=0, le=100,
        description="Probability at most this percent (INCLUSIVE).")] = None,
    booked_min: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_14_2,
        description="CLOSED amount at least this much (INCLUSIVE). Implies "
                    "close_outcome in (won, won_provisional).")] = None,
    booked_max: Annotated[Decimal | None, Query(
        ge=0, le=MONEY_MAX_14_2,
        description="CLOSED amount at most this much (INCLUSIVE).")] = None,
    # Created window -- added with the toolbar control on the Opportunities
    # grid, and added HERE in the same change for the reason the comment above
    # gives: the grid sends its filter state to the fetch and the export
    # alike, so a param the list accepts and the export ignores means the file
    # quietly holds more rows than the screen.
    date_from: Annotated[str | None, Query(
        description="created_at >= (yyyy-mm-dd), INCLUSIVE.")] = None,
    date_to: Annotated[str | None, Query(
        description="created_at <= (yyyy-mm-dd), INCLUSIVE to end of day.")] = None,
    name_contains: Annotated[str | None, Query(
        max_length=200, description="Deal NAME contains this text.")] = None,
    account_contains: Annotated[str | None, Query(
        max_length=200, description="ACCOUNT name contains this text.")] = None,
    sort: Annotated[str | None, Query(description="name|account|owner|tcv|booked|close_date|probability|stage|heat|created|updated")] = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
    columns: Annotated[str | None, Query(description="Comma-list of response fields to include.")] = None,
) -> StreamingResponse:
    """Export the opportunities list exactly as filtered (FR-R-11 / FR-B-04)."""
    from src.routers.opportunities import list_opportunities

    fmt_norm = _check_format(fmt)
    filters = {
        "q": q, "stage": stage, "close_outcome": close_outcome, "heat": heat,
        "engagement_type": engagement_type, "region_id": region_id,
        "account_id": account_id, "owner_user_id": owner_user_id,
        "primary_contact_id": primary_contact_id,
        "service_offering_id": service_offering_id,
        "has_promise": has_promise, "open_only": open_only,
        "close_date_from": close_date_from, "close_date_to": close_date_to,
        "outcome_from": outcome_from, "outcome_to": outcome_to,
        "tcv_min": tcv_min, "tcv_max": tcv_max,
        "prob_min": prob_min, "prob_max": prob_max,
        "booked_min": booked_min, "booked_max": booked_max,
        "date_from": date_from, "date_to": date_to,
        "name_contains": name_contains, "account_contains": account_contains,
        "sort": sort, "order": order,
    }
    rows = await _drain(
        lambda **p: list_opportunities(
            actor, session, q=q, stage=stage, close_outcome=close_outcome,
            heat=heat, engagement_type=engagement_type, region_id=region_id,
            account_id=account_id, owner_user_id=owner_user_id,
            primary_contact_id=primary_contact_id,
            has_promise=has_promise, open_only=open_only,
            close_date_from=close_date_from, close_date_to=close_date_to,
            outcome_from=outcome_from, outcome_to=outcome_to,
            tcv_min=tcv_min, tcv_max=tcv_max,
            prob_min=prob_min, prob_max=prob_max,
            booked_min=booked_min, booked_max=booked_max,
            service_offering_id=service_offering_id,
            date_from=date_from, date_to=date_to,
            name_contains=name_contains, account_contains=account_contains,
            sort=sort, order=order, **p
        ),
        "opportunities",
    )
    return await _render_entity(
        actor=actor, session=session, dataset="opportunities", fmt=fmt_norm,
        columns=columns, rows=rows, filters=filters,
    )


# ---------------------------------------------------------------------------
# Revenue Attainment
# ---------------------------------------------------------------------------


@router.get("/revenue-attainment.{fmt}")
async def export_revenue_attainment(
    actor: CurrentActor,
    session: DbSession,
    fmt: Annotated[str, Path(description="One of csv, xlsx, pdf")],
    fiscal_year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
    group_by: Annotated[str, Query(description="salesperson|service|region")] = "salesperson",
    coverage_band: Annotated[str, Query(description="all|under|ontrack|over")] = "all",
    q: Annotated[str | None, Query(description="Name substring filter.")] = None,
    top_n: Annotated[int | None, Query(ge=1, le=1000, description="Keep the top N of the sorted set.")] = None,
    sort: Annotated[str, Query(description="name|target|bob|forecast|won|gap|coverage")] = "coverage",
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
    columns: Annotated[str | None, Query(description="Comma-list of response fields to include.")] = None,
    region_id: Annotated[
        str | None,
        Query(description='Region narrowing, as on screen ("unassigned" is a value).'),
    ] = None,
    service_offering_id: Annotated[
        str | None, Query(description="Service-offering narrowing, as on screen."),
    ] = None,
) -> StreamingResponse:
    """Export the Revenue Attainment table as filtered on screen.

    Reads the ONE cockpit read model (`/reports/bob-cockpit`) and applies the
    page's own axis / search / band / sort / top-N controls via the pure
    `export_rules` helpers. No revenue is computed here: every money figure is
    the cockpit's own (level-selected targets, FX-converted, firm and
    provisional split), and per-row attainment comes from the Formula Library.

    Authorization is inherited from the cockpit route — a `sales_rep` or
    restricted partner is refused there, so they are refused here too.
    """
    from src.routers.reports import bob_cockpit

    fmt_norm = _check_format(fmt)
    if group_by not in ATTAINMENT_AXES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown group_by {group_by!r}. Supported: {sorted(ATTAINMENT_AXES)}",
        )
    if coverage_band not in ATTAINMENT_BANDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown coverage_band {coverage_band!r}. Supported: {sorted(ATTAINMENT_BANDS)}",
        )
    sort_key = sort if sort in ATTAINMENT_SORT_KEYS else "coverage"

    # The region narrowing goes to the cockpit, not to a filter applied here:
    # an export is the list route RENDERED, so filter parity stays structural.
    payload = await bob_cockpit(
        actor, session, fiscal_year=fiscal_year, region_id=region_id,
        service_offering_id=service_offering_id,
    )
    axis_rows = list(payload.get(ATTAINMENT_AXES[group_by]) or [])
    rows = filter_attainment_rows(
        axis_rows,
        search=q,
        coverage_band=coverage_band,
        top_n=top_n,
        sort_key=sort_key,
        order=order,
    )
    filters = {
        "fiscal_year": payload.get("fiscal_year", fiscal_year),
        "group_by": group_by, "coverage_band": coverage_band, "q": q,
        "top_n": top_n, "sort": sort_key, "order": order,
        "region_id": region_id,
        "service_offering_id": service_offering_id,
        # Provenance the reader needs to trust the numbers — the cockpit's own
        # honesty flags travel into the audit row with the file.
        "fx_indicative": payload.get("fx_indicative"),
        "is_indicative": payload.get("is_indicative"),
    }
    return await _render_entity(
        actor=actor, session=session, dataset="revenue_attainment",
        fmt=fmt_norm, columns=columns, rows=rows, filters=filters,
    )


@router.get("/agent-activity.{fmt}")
async def export_agent_activity(
    actor: CurrentActor,
    session: DbSession,
    fmt: Annotated[str, Path(description="One of csv, xlsx, pdf")],
    window_days: Annotated[int, Query(ge=1, le=365)] = 30,
    date_from: Annotated[str | None, Query(description="ISO date; overrides window_days.")] = None,
    date_to: Annotated[str | None, Query(description="ISO date, inclusive.")] = None,
    agent_id: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query(description="One status or a comma-list.")] = None,
    columns: Annotated[str | None, Query(description="Comma-list of response fields to include.")] = None,
) -> StreamingResponse:
    """Export the agent activity feed exactly as filtered.

    Filter parity is STRUCTURAL, not hand-maintained: this calls the same
    `list_activity` the grid calls, with the same arguments, page by page. There
    is no second query builder to keep in step — the rule this project keeps for
    every list export.

    Leadership-gated where the page's own gate lives: `list_activity` raises for
    anyone below sales_manager, so the file cannot be pulled by someone who could
    not have read the screen.

    No confidence column (H-3 / F-15). The score is three uncalibrated constants
    shown nowhere in the product; in a spreadsheet it would read as a
    measurement.
    """
    from datetime import date as _date

    from src.routers._filters import parse_csv_str
    from src.services.agent_telemetry_service import AgentTelemetryService
    from src.services.export_rules import hitl_status_label

    fmt_norm = _check_format(fmt)
    filters = {
        "window_days": window_days, "date_from": date_from, "date_to": date_to,
        "agent_id": agent_id, "status": status,
    }

    def _d(raw: str | None) -> _date | None:
        if not raw:
            return None
        try:
            return _date.fromisoformat(raw)
        except ValueError:
            raise Validation(
                f"Unparseable date {raw!r} — use ISO format (YYYY-MM-DD)."
            ) from None

    svc = AgentTelemetryService(session, actor)
    gathered: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = await svc.list_activity(
            window_days=window_days,
            date_from=_d(date_from),
            date_to=_d(date_to),
            agent_id=parse_csv_str(agent_id),
            status=parse_csv_str(status),
            limit=EXPORT_PAGE_SIZE,
            offset=offset,
        )
        total = int(page.get("total") or 0)
        if total > MAX_EXPORT_ROWS:
            raise Validation(
                f"This export matches {total:,} runs — more than the "
                f"{MAX_EXPORT_ROWS:,}-row limit for a single file. Narrow the "
                f"filter (period, agent, approval) and try again."
            )
        items = page.get("items") or []
        gathered.extend(items)
        offset += len(items)
        if len(items) < EXPORT_PAGE_SIZE or offset >= total:
            break

    rows = [
        {
            **it,
            # Labelled, never the raw enum: "not_required" in a spreadsheet cell
            # is the same defect as on a screen.
            "hitl_status_label": hitl_status_label(it.get("hitl_status")),
        }
        for it in gathered
    ]

    return await _render_entity(
        actor=actor, session=session, dataset="agent-activity", fmt=fmt_norm,
        columns=columns, rows=rows, filters=filters,
    )


@router.get("/audit.{fmt}")
async def export_audit(
    actor: CurrentActor,
    session: DbSession,
    fmt: Annotated[str, Path(description="One of csv, xlsx, pdf")],
    entity_type: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    action: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    user_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    entity_id: Annotated[uuid.UUID | None, Query(description="Narrow to one record.")] = None,
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
    include_system: Annotated[bool, Query()] = False,
    columns: Annotated[str | None, Query(description="Comma-list of response fields to include.")] = None,
) -> StreamingResponse:
    """Export the audit log exactly as filtered.

    Admin-only, enforced where the page's own gate lives — `global_log` raises
    for anyone outside GLOBAL_LOG_ROLES, so the file cannot be pulled by someone
    who could not have read the screen. Deliberately NOT offered on a record's
    own history card: that panel is visible to anyone who can see the record
    (org-wide for reps since the 2026-08-12 RBAC amendment), and a download
    button there would be a bulk who-did-what extraction surface. Narrowing this
    export with `entity_id` answers the same question through the audited path.

    Rows are FLATTENED one per field change (see export_rules "audit") so the
    file can be filtered and pivoted; a lifecycle event with no diffs still
    contributes exactly one row.

    Every file still leaves an `export.generated` audit row — so exporting the
    audit trail is itself audited, which is the correct recursion.
    """
    from src.routers._filters import parse_csv_str, parse_csv_uuid
    from src.services import audit_rules
    from src.services.audit_read_service import AuditReadService

    fmt_norm = _check_format(fmt)
    filters = {
        "entity_type": entity_type, "action": action, "user_id": user_id,
        "entity_id": entity_id, "date_from": date_from, "date_to": date_to,
        "include_system": include_system,
    }

    def _dt(raw: str | None) -> datetime | None:
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            raise Validation(
                f"Unparseable date {raw!r} — use ISO format (YYYY-MM-DD)."
            ) from None

    svc = AuditReadService(session, actor)
    # Paged rather than one huge query, and refused past the ceiling instead of
    # silently truncated — the same contract `_drain` gives the list exports.
    gathered: list[dict[str, Any]] = []
    offset = 0
    while True:
        page, total = await svc.global_log(
            entity_types=parse_csv_str(entity_type),
            actions=parse_csv_str(action),
            user_ids=parse_csv_uuid(user_id, "user_id"),
            entity_id=entity_id,
            date_from=_dt(date_from),
            date_to=_dt(date_to),
            include_system=include_system,
            limit=EXPORT_PAGE_SIZE,
            offset=offset,
        )
        if total > MAX_EXPORT_ROWS:
            raise Validation(
                f"This export matches {total:,} audit entries — more than the "
                f"{MAX_EXPORT_ROWS:,}-row limit for a single file. Narrow the "
                f"filter (date range, record type, action) and try again."
            )
        gathered.extend(page)
        offset += len(page)
        if len(page) < EXPORT_PAGE_SIZE or offset >= total:
            break

    # Flatten: one row per change, one row for a change-less lifecycle event.
    rows: list[dict[str, Any]] = []
    for e in gathered:
        base = {
            "ts": e.get("ts"),
            "actor_name": e.get("actor_name"),
            "action_label": e.get("action_label"),
            # Labelled, never the raw code: an export must not put
            # "field_change" in a spreadsheet cell any more than on a screen.
            "category": audit_rules.category_label(str(e.get("category") or "")),
            "entity_type": audit_rules.entity_type_label(str(e.get("entity_type") or "")),
            "entity_label": e.get("entity_label"),
        }
        changes = e.get("changes") or []
        if not changes:
            rows.append({**base, "field_label": None, "previous": None, "current": None})
            continue
        for c in changes:
            rows.append({
                **base,
                "field_label": c.get("field_label"),
                # "not recorded" is not the same as blank — the file must carry
                # that distinction the way the screen does, or a reader will
                # take an empty cell to mean the field used to be empty.
                "previous": "(not recorded)" if c.get("previous_missing") else c.get("previous"),
                "current": c.get("current"),
            })

    return await _render_entity(
        actor=actor, session=session, dataset="audit", fmt=fmt_norm,
        columns=columns, rows=rows, filters=filters,
    )


@router.get("/research-spend.{fmt}")
async def export_research_spend(
    actor: CurrentActor,
    session: DbSession,
    fmt: Annotated[str, Path(description="One of csv, xlsx, pdf")],
    cut: Annotated[str, Query(pattern="^(company|agent|service)$")] = "company",
    days: Annotated[int, Query(ge=1, le=366)] = 30,
) -> StreamingResponse:
    """What company research cost, one cut of the ledger. Leadership only (403
    with a reason otherwise); the rows are the ones `GET /research/spend` pages
    through, whole, and `render` audits the download."""
    from src.services import research_rules
    from src.services.research_ledger_service import ResearchLedgerService
    from src.services.research_service import ResearchService

    fmt_norm = _check_format(fmt)
    ledger = ResearchLedgerService(session, actor)
    await ResearchService(session, actor)._require_enabled()
    rows = await ledger.spend(cut=cut, days=days)
    label = research_rules.SERVICE_LABELS
    flat = [
        {
            "name": (
                r.get("name") or r.get("agent") or label.get(r.get("service"), r.get("service"))
            ),
            "in_staffmind": r.get("in_staffmind") if cut == "company" else None,
            "by_service": (
                {label.get(k, k): v for k, v in r["by_service"].items()}
                if cut == "company" else None
            ),
            "total": r["total"],
        }
        for r in rows
    ]
    return await _render_entity(
        actor=actor, session=session, dataset="research_spend", fmt=fmt_norm,
        columns=None, rows=flat, filters={"cut": cut, "days": days},
    )


# ---------------------------------------------------------------------------
# The canonical reports (declared last — this path pattern is a catch-all)
# ---------------------------------------------------------------------------


@router.get("/{report_name}.{fmt}")
async def export(
    actor: CurrentActor,
    session: DbSession,
    report_name: str = Path(..., description="Report key, e.g. pipeline"),
    fmt: str = Path(..., description="One of csv, xlsx, pdf"),
    base_currency: str = Query(
        default="USD",
        min_length=3,
        max_length=3,
        pattern="^[A-Z]{3}$",
        description="ISO 4217 base currency for any FX conversion.",
    ),
) -> StreamingResponse:
    """Render a report in the requested format.

    Path examples:
      * GET /api/v1/exports/pipeline.csv
      * GET /api/v1/exports/goal_rollup.xlsx?base_currency=USD
      * GET /api/v1/exports/multi_currency_rollup.pdf?base_currency=EUR

    Authorization: any authenticated actor; the underlying ExportService
    pulls data via OpportunityService / GoalService / FxRateService and
    therefore inherits region + restricted-partner scope (IR-4).
    """
    fmt_norm = _check_format(fmt)
    svc = ExportService(session, actor)
    payload = await svc.export_report(
        report_name, fmt_norm, base_currency=base_currency
    )
    return _stream(payload, report_name, fmt_norm)
