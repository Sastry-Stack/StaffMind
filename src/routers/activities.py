"""Activities + Action Items HTTP routes. Spec: §05.10, §05.11."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Literal

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from src.core.deps import CurrentActor, DbSession
from src.models.account import Account
from src.models.activity_transcript import ActionItemStatus, Activity, ActivityType
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.models.user import User
from src.schemas.activity import (
    ActionItemCreate,
    ActionItemList,
    ActionItemRead,
    ActionItemReschedule,
    ActivityCreate,
    ActivityList,
    ActivityRead,
)
from src.services.activity_service import ActivityService

router = APIRouter(prefix="/api/v1", tags=["activities"])


async def _task_labels(session, items) -> list[ActionItemRead]:  # type: ignore[no-untyped-def]
    """What each task is attached to, in words (`anchor_kind` +
    `anchor_label`) - one small lookup per kind for the whole list, never
    one per task. The most specific link wins: opportunity (Staffing
    requirement or Services deal), then lead, then account, then contact.

    Every lookup states the org and is an ORM read, so the division
    partition applies to it as to the tasks themselves."""
    items = list(items)
    if not items:
        return []
    from src.models.requirement import Requirement

    orgs = {i.org_id for i in items}

    async def names(model, cols, ids):  # type: ignore[no-untyped-def]
        ids = {x for x in ids if x}
        if not ids:
            return {}
        rows = (await session.execute(
            select(model.id, *cols).where(model.org_id.in_(orgs)).where(model.id.in_(ids))
        )).all()
        return {r[0]: r[1:] for r in rows}

    reqs = await names(Requirement, (Requirement.title, Requirement.short_id), (i.requirement_id for i in items))
    opps = await names(Opportunity, (Opportunity.name,), (i.opportunity_id for i in items))
    leads = await names(Lead, (Lead.subject,), (i.lead_id for i in items))
    accts = await names(Account, (Account.name,), (i.account_id for i in items))
    conts = await names(Contact, (Contact.first_name, Contact.last_name), (i.contact_id for i in items))

    out: list[ActionItemRead] = []
    for i in items:
        r = ActionItemRead.model_validate(i)
        if i.requirement_id in reqs:
            title, short = reqs[i.requirement_id]
            r.anchor_kind, r.anchor_label = "requirement", f"{title} ({short})" if short else title
        elif i.opportunity_id in opps:
            r.anchor_kind, r.anchor_label = "opportunity", opps[i.opportunity_id][0]
        elif i.lead_id in leads:
            r.anchor_kind, r.anchor_label = "lead", leads[i.lead_id][0]
        elif i.account_id in accts:
            r.anchor_kind, r.anchor_label = "account", accts[i.account_id][0]
        elif i.contact_id in conts:
            first, last = conts[i.contact_id]
            r.anchor_kind, r.anchor_label = "contact", f"{first or ''} {last or ''}".strip() or "Contact"
        out.append(r)
    return out


async def _resolve_activity_names(
    session, items: Iterable[Activity],
) -> list[ActivityRead]:
    """Batch-resolve account/contact/lead/opportunity display names for a
    set of activities and bake them onto the response. Avoids N+1 — issues
    at most five small lookups per response."""
    items = list(items)
    if not items:
        return []
    account_ids = {a.account_id for a in items if a.account_id}
    contact_ids = {a.contact_id for a in items if a.contact_id}
    lead_ids = {a.lead_id for a in items if a.lead_id}
    opp_ids = {a.opportunity_id for a in items if a.opportunity_id}
    owner_ids = {a.owner_user_id for a in items if a.owner_user_id}

    account_names: dict[uuid.UUID, str] = {}
    if account_ids:
        rows = (await session.execute(
            select(Account.id, Account.name).where(Account.id.in_(account_ids))
        )).all()
        account_names = {r[0]: r[1] for r in rows}

    contact_names: dict[uuid.UUID, str] = {}
    if contact_ids:
        rows = (await session.execute(
            select(Contact.id, Contact.first_name, Contact.last_name).where(
                Contact.id.in_(contact_ids)
            )
        )).all()
        contact_names = {r[0]: f"{r[1] or ''} {r[2] or ''}".strip() or 'Contact' for r in rows}

    lead_subjects: dict[uuid.UUID, str] = {}
    if lead_ids:
        rows = (await session.execute(
            select(Lead.id, Lead.subject).where(Lead.id.in_(lead_ids))
        )).all()
        lead_subjects = {r[0]: r[1] for r in rows}

    opp_names: dict[uuid.UUID, str] = {}
    if opp_ids:
        rows = (await session.execute(
            select(Opportunity.id, Opportunity.name).where(Opportunity.id.in_(opp_ids))
        )).all()
        opp_names = {r[0]: r[1] for r in rows}

    # Talent Solutions (2026-12-11): an activity on a Staffing opportunity is
    # labelled by the requirement's title and REQ- reference.
    req_ids = {a.requirement_id for a in items if getattr(a, "requirement_id", None)}
    req_labels: dict[uuid.UUID, tuple[str, str | None]] = {}
    if req_ids:
        from src.models.requirement import Requirement

        org_ids = {a.org_id for a in items}
        rows = (await session.execute(
            select(Requirement.id, Requirement.title, Requirement.short_id)
            .where(Requirement.org_id.in_(org_ids))
            .where(Requirement.id.in_(req_ids))
        )).all()
        req_labels = {r[0]: (r[1], r[2]) for r in rows}

    owner_names: dict[uuid.UUID, str] = {}
    if owner_ids:
        rows = (await session.execute(
            select(User.id, User.first_name, User.last_name).where(
                User.id.in_(owner_ids)
            )
        )).all()
        owner_names = {
            r[0]: f"{r[1] or ''} {r[2] or ''}".strip() or 'User' for r in rows
        }

    out: list[ActivityRead] = []
    for a in items:
        resp = ActivityRead.model_validate(a)
        resp.account_name = account_names.get(a.account_id) if a.account_id else None
        resp.contact_name = contact_names.get(a.contact_id) if a.contact_id else None
        resp.lead_subject = lead_subjects.get(a.lead_id) if a.lead_id else None
        resp.opportunity_name = opp_names.get(a.opportunity_id) if a.opportunity_id else None
        rq = req_labels.get(a.requirement_id) if getattr(a, "requirement_id", None) else None
        resp.requirement_title, resp.requirement_short_id = rq if rq else (None, None)
        resp.owner_name = owner_names.get(a.owner_user_id) if a.owner_user_id else None
        out.append(resp)
    return out


@router.get("/activities", response_model=ActivityList)
async def list_activities(
    actor: CurrentActor,
    session: DbSession,
    account_id: uuid.UUID | None = Query(default=None),
    contact_id: uuid.UUID | None = Query(default=None),
    lead_id: uuid.UUID | None = Query(default=None),
    opportunity_id: uuid.UUID | None = Query(default=None),
    activity_type: ActivityType | None = Query(default=None),
    # Today's Meetings cards open this list (2026-12-14): held this week /
    # this month, a meeting source, and only the viewer's own.
    meeting_source: str | None = Query(default=None, max_length=40),
    period: Literal["week", "month", "quarter", "year", "all"] | None = Query(default=None),
    mine: bool = Query(default=False),
    limit: int = Query(default=50, le=200),
    offset: int = Query(default=0, ge=0),
) -> ActivityList:
    svc = ActivityService(session, actor)
    items, total = await svc.list(
        account_id=account_id,
        contact_id=contact_id,
        lead_id=lead_id,
        opportunity_id=opportunity_id,
        activity_type=activity_type,
        meeting_source=meeting_source,
        period=period,
        only_mine=mine,
        limit=limit,
        offset=offset,
    )
    return ActivityList(
        items=await _resolve_activity_names(session, items), total=total
    )


@router.post(
    "/activities", response_model=ActivityRead, status_code=status.HTTP_201_CREATED
)
async def create_activity(
    actor: CurrentActor, session: DbSession, body: ActivityCreate
) -> ActivityRead:
    svc = ActivityService(session, actor)
    activity = await svc.create(**body.model_dump())
    resolved = await _resolve_activity_names(session, [activity])
    return resolved[0]


@router.get("/activities/{activity_id}", response_model=ActivityRead)
async def get_activity(
    actor: CurrentActor, session: DbSession, activity_id: uuid.UUID
) -> ActivityRead:
    svc = ActivityService(session, actor)
    activity = await svc.get(activity_id)
    resolved = await _resolve_activity_names(session, [activity])
    return resolved[0]


@router.get("/action-items", response_model=ActionItemList)
async def list_action_items(
    actor: CurrentActor,
    session: DbSession,
    owner_user_id: uuid.UUID | None = Query(default=None),
    opportunity_id: uuid.UUID | None = Query(default=None),
    lead_id: uuid.UUID | None = Query(default=None),
    status_: ActionItemStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, le=200),
    offset: int = Query(default=0, ge=0),
) -> ActionItemList:
    svc = ActivityService(session, actor)
    items, total = await svc.list_action_items(
        owner_user_id=owner_user_id,
        opportunity_id=opportunity_id,
        lead_id=lead_id,
        status=status_,
        limit=limit,
        offset=offset,
    )
    return ActionItemList(items=await _task_labels(session, items), total=total)


@router.post(
    "/action-items",
    response_model=ActionItemRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_action_item(
    actor: CurrentActor, session: DbSession, body: ActionItemCreate
) -> ActionItemRead:
    svc = ActivityService(session, actor)
    ai = await svc.create_action_item(**body.model_dump())
    return (await _task_labels(session, [ai]))[0]


@router.post("/action-items/{action_item_id}/complete", response_model=ActionItemRead)
async def complete_action_item(
    actor: CurrentActor, session: DbSession, action_item_id: uuid.UUID
) -> ActionItemRead:
    svc = ActivityService(session, actor)
    ai = await svc.complete_action_item(action_item_id)
    return ActionItemRead.model_validate(ai)


@router.patch("/action-items/{action_item_id}", response_model=ActionItemRead)
async def reschedule_action_item(
    actor: CurrentActor,
    session: DbSession,
    action_item_id: uuid.UUID,
    body: ActionItemReschedule,
) -> ActionItemRead:
    """Move a task's due date (keeps it OPEN)."""
    svc = ActivityService(session, actor)
    ai = await svc.reschedule_action_item(action_item_id, due_date=body.due_date)
    return ActionItemRead.model_validate(ai)


@router.post("/action-items/{action_item_id}/reopen", response_model=ActionItemRead)
async def reopen_action_item(
    actor: CurrentActor, session: DbSession, action_item_id: uuid.UUID
) -> ActionItemRead:
    """Reopen a completed/cancelled task back to OPEN."""
    svc = ActivityService(session, actor)
    ai = await svc.reopen_action_item(action_item_id)
    return ActionItemRead.model_validate(ai)
