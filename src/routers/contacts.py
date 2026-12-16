"""Contact routes. Spec: §04.3."""

from __future__ import annotations

import uuid
from typing import Annotated

import structlog
from fastapi import APIRouter, Query, status

from src.core.deps import CurrentActor, DbSession
from src.routers._filters import parse_csv_uuid
from src.schemas.common import PaginatedResponse
from src.schemas.contact import (
    BulkAssignOwnerRequest,
    BulkAssignOwnerResponse,
    BulkContactIdsRequest,
    BulkOperationResponse,
    BulkOwnerAssignment,
    ContactCreate,
    ContactResponse,
    ContactUpdate,
)
from src.services.contact_service import ContactService

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/api/v1/contacts", tags=["contacts"])


def _to_response(c) -> ContactResponse:  # type: ignore[no-untyped-def]
    return ContactResponse.model_validate(c, from_attributes=True)


@router.get("", response_model=PaginatedResponse[ContactResponse])
async def list_contacts(
    actor: CurrentActor, session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    account_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    owner_user_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    contact_id: Annotated[str | None, Query(
        alias="id",
        description="One value or comma-list of contact ids.")] = None,
    region_id: Annotated[str | None, Query(
        description="One value or comma-list. Matches the OWNING ACCOUNT's "
                    "region — a contact has none of its own.")] = None,
    q: Annotated[str | None, Query()] = None,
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
) -> PaginatedResponse[ContactResponse]:
    svc = ContactService(session, actor)
    items, total = await svc.list(
        account_id=parse_csv_uuid(account_id, "account_id"),
        owner_user_id=parse_csv_uuid(owner_user_id, "owner_user_id"),
        q=q, sort=sort, order=order,
        date_from=date_from, date_to=date_to,
        name_contains=name_contains, email_contains=email_contains,
        account_contains=account_contains,
        is_hiring_manager=is_hiring_manager,
        region_id=parse_csv_uuid(region_id, "region_id"),
        contact_id=parse_csv_uuid(contact_id, "id"),
        limit=page_size, offset=(page - 1) * page_size,
    )
    # `svc.list` returns enriched dicts (denormalized owner / account /
    # last_activity_at / latest_lead_status). ContactResponse validates them
    # directly. `get` and `create` still return Contact instances and use
    # the from_attributes path below.
    return PaginatedResponse(
        items=[ContactResponse.model_validate(d) for d in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=ContactResponse, status_code=status.HTTP_201_CREATED)
async def create_contact(
    actor: CurrentActor, session: DbSession, payload: ContactCreate
) -> ContactResponse:
    svc = ContactService(session, actor)
    c = await svc.create(
        account_id=payload.account_id,
        first_name=payload.first_name,
        last_name=payload.last_name,
        email=payload.email,
        phone=payload.phone,
        title=payload.title,
        linkedin_url=payload.linkedin_url,
        is_primary=payload.is_primary,
        is_decision_maker=payload.is_decision_maker,
        is_influencer=payload.is_influencer,
        owner_user_id=payload.owner_user_id,
        lifecycle_stage=payload.lifecycle_stage,
        lead_status=payload.lead_status,
        preferred_channel=payload.preferred_channel,
        last_interaction_at=payload.last_interaction_at,
        notes=payload.notes,
        is_hiring_manager=payload.is_hiring_manager,
        contact_department=payload.contact_department,
        reports_to=payload.reports_to,
        team_size=payload.team_size,
        hires_for=payload.hires_for,
        contact_source=payload.contact_source,
        location=payload.location,
        next_follow_up_on=payload.next_follow_up_on,
        next_follow_up_note=payload.next_follow_up_note,
    )
    # Research the new contact when the org has it switched on. Inside the same
    # request transaction, and never able to fail the create.
    try:
        from src.services.research_service import ResearchService

        async with session.begin_nested():
            await ResearchService(session, actor).on_contact_created(c)
    except Exception as exc:
        log.warning("research.on_contact_created_failed", error=str(exc))
    return _to_response(c)


@router.get("/{contact_id}", response_model=ContactResponse)
async def get_contact(
    actor: CurrentActor, session: DbSession, contact_id: uuid.UUID
) -> ContactResponse:
    svc = ContactService(session, actor)
    # Enriched detail read: account name, owner, last activity, latest lead
    # status, and the open-opportunities count — the fields the detail page
    # was rendering blank / as 0.
    return ContactResponse.model_validate(await svc.get_detail(contact_id))


@router.get("/{contact_id}/relationship-health")
async def get_relationship_health(
    actor: CurrentActor, session: DbSession, contact_id: uuid.UUID
) -> dict:
    """Explained relationship health for one contact.

    Deterministic arithmetic over this contact's logged activity rows — the
    score is the exact clamped sum of the returned factors, each carrying its
    evidence. No model call, no confidence, no sentiment (see `honest_gaps`).
    Contacts with no logged interaction return `score: null` +
    `band: "unestablished"` rather than a number the data can't support.
    """
    return await ContactService(session, actor).relationship_health(contact_id)


@router.patch("/{contact_id}", response_model=ContactResponse)
async def update_contact(
    actor: CurrentActor,
    session: DbSession,
    contact_id: uuid.UUID,
    payload: ContactUpdate,
) -> ContactResponse:
    """PATCH a contact. Every field optional — only present keys are
    written. `owner_user_id: null` unassigns; omitting the key leaves
    ownership unchanged. Role-gated server-side (see ContactService.update)."""
    # `exclude_unset=True` is critical — it lets us distinguish "key
    # absent" (no change) from "key present and null" (set to NULL).
    body = payload.model_dump(exclude_unset=True)
    svc = ContactService(session, actor)
    # Translate `key not in body` to the service's `_NOT_SET` sentinel.
    from src.services.contact_service import _NOT_SET
    contact = await svc.update(
        contact_id,
        account_id       = body.get("account_id", _NOT_SET),
        first_name       = body.get("first_name", _NOT_SET),
        last_name        = body.get("last_name", _NOT_SET),
        email            = body.get("email", _NOT_SET),
        phone            = body.get("phone", _NOT_SET),
        title            = body.get("title", _NOT_SET),
        linkedin_url     = body.get("linkedin_url", _NOT_SET),
        is_primary       = body.get("is_primary", _NOT_SET),
        is_decision_maker= body.get("is_decision_maker", _NOT_SET),
        is_influencer    = body.get("is_influencer", _NOT_SET),
        owner_user_id    = body.get("owner_user_id", _NOT_SET),
        lifecycle_stage  = body.get("lifecycle_stage", _NOT_SET),
        lead_status      = body.get("lead_status", _NOT_SET),
        preferred_channel= body.get("preferred_channel", _NOT_SET),
        last_interaction_at = body.get("last_interaction_at", _NOT_SET),
        notes            = body.get("notes", _NOT_SET),
        is_hiring_manager = body.get("is_hiring_manager", _NOT_SET),
        contact_department = body.get("contact_department", _NOT_SET),
        reports_to = body.get("reports_to", _NOT_SET),
        team_size = body.get("team_size", _NOT_SET),
        hires_for = body.get("hires_for", _NOT_SET),
        contact_source = body.get("contact_source", _NOT_SET),
        location = body.get("location", _NOT_SET),
        next_follow_up_on = body.get("next_follow_up_on", _NOT_SET),
        next_follow_up_note = body.get("next_follow_up_note", _NOT_SET),
    )
    return _to_response(contact)


@router.post("/bulk-assign-owner", response_model=BulkAssignOwnerResponse)
async def bulk_assign_owner(
    actor: CurrentActor,
    session: DbSession,
    payload: BulkAssignOwnerRequest,
) -> BulkAssignOwnerResponse:
    """Assign owner_user_id for up to 200 contacts in one transaction.
    Response carries the prior assignments so the frontend can implement
    Undo by re-POSTing them. Role: sales_manager+ enforced in service."""
    svc = ContactService(session, actor)
    pairs = [(a.contact_id, a.owner_user_id) for a in payload.assignments]
    prior = await svc.bulk_assign_owner(pairs)
    return BulkAssignOwnerResponse(
        previous_assignments=[
            BulkOwnerAssignment(contact_id=cid, owner_user_id=owner)
            for cid, owner in prior
        ],
        updated=len(prior),
    )


@router.post("/bulk-delete", response_model=BulkOperationResponse)
async def bulk_delete(
    actor: CurrentActor,
    session: DbSession,
    payload: BulkContactIdsRequest,
) -> BulkOperationResponse:
    """Soft-delete up to 200 contacts. Role: org_admin+ in service."""
    svc = ContactService(session, actor)
    n = await svc.bulk_delete(list(payload.contact_ids))
    return BulkOperationResponse(affected=n)


@router.post("/bulk-restore", response_model=BulkOperationResponse)
async def bulk_restore(
    actor: CurrentActor,
    session: DbSession,
    payload: BulkContactIdsRequest,
) -> BulkOperationResponse:
    """Restore soft-deleted contacts — Undo for bulk-delete. Role:
    org_admin+ in service."""
    svc = ContactService(session, actor)
    n = await svc.bulk_restore(list(payload.contact_ids))
    return BulkOperationResponse(affected=n)
