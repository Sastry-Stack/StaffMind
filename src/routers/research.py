"""Company research HTTP surface: the brief, "new since you last looked",
the paged news, "Check again now", and Following (follow, also-competitors,
unfollow).

Every route is gated by the org's `research_enabled` switch
(404 while off) and by the record's own service (cross-region is a 404).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.core.rate_limit import rate_limit_per_actor
from src.routers._filters import parse_csv_uuid
from src.services.research_brief_service import ResearchBriefService
from src.services.research_ledger_service import ResearchLedgerService
from src.services.research_service import FOLLOW_QUERY_MAX, ResearchService, subject_dict
from src.services.research_watch_service import ResearchWatchService

router = APIRouter(prefix="/api/v1/research", tags=["research"])


class UseThisRequest(BaseModel):
    fact_id: uuid.UUID
    #: Talent Solutions: the person agreed to replace a value they had typed
    #: (sent after a 409 USE_THIS_NEEDS_CONFIRM). Ignored for Services.
    replace: bool = False


class CompetitorsRequest(BaseModel):
    names: list[str] = Field(max_length=50)


class FollowRequest(BaseModel):
    query: str = Field(max_length=FOLLOW_QUERY_MAX)


class SubjectPatch(BaseModel):
    follow_competitors: bool


class JoinRequest(BaseModel):
    kind: Literal["accounts", "contacts"]
    record_id: uuid.UUID


@router.post("/brief/{kind}/{record_id}/use")
async def use_this(
    actor: CurrentActor, session: DbSession, kind: str, record_id: uuid.UUID,
    body: UseThisRequest,
) -> dict[str, Any]:
    """Copy one researched value onto the record (a person's action, audited)."""
    return await ResearchBriefService(session, actor).use_this(
        kind, record_id, body.fact_id, replace=body.replace
    )


@router.put("/brief/{kind}/{record_id}/competitors")
async def set_competitors(
    actor: CurrentActor, session: DbSession, kind: str, record_id: uuid.UUID,
    body: CompetitorsRequest,
) -> list[dict[str, Any]]:
    return await ResearchBriefService(session, actor).set_competitors(kind, record_id, body.names)


@router.post(
    "/brief/{kind}/{record_id}/check",
    dependencies=[Depends(rate_limit_per_actor("research-check", limit=10))],
)
async def check_again_now(
    actor: CurrentActor, session: DbSession, kind: str, record_id: uuid.UUID
) -> dict[str, str]:
    run = await ResearchService(session, actor).check_now(kind, record_id)
    return {"run_id": str(run.id), "status": run.status}


@router.get("/brief/{kind}/{record_id}")
async def get_brief(
    actor: CurrentActor, session: DbSession, kind: str, record_id: uuid.UUID
) -> dict[str, Any]:
    """The record's brief. Opening a never-researched record queues its first run."""
    return await ResearchBriefService(session, actor).brief(kind, record_id)


@router.get("/brief/accounts/{record_id}/glance")
async def get_account_glance(
    actor: CurrentActor, session: DbSession, record_id: uuid.UUID
) -> dict[str, Any]:
    """What the account page shows of its brief. Never queues a run."""
    return await ResearchBriefService(session, actor).glance(record_id)


@router.get("/brief/{kind}/{record_id}/summary")
async def get_summary(
    actor: CurrentActor, session: DbSession, kind: str, record_id: uuid.UUID
) -> dict[str, Any]:
    """The brief's written summary, produced only when asked."""
    return await ResearchBriefService(session, actor).summary(kind, record_id)


@router.post(
    "/brief/{kind}/{record_id}/viewed",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def mark_brief_viewed(
    actor: CurrentActor, session: DbSession, kind: str, record_id: uuid.UUID
) -> None:
    await ResearchService(session, actor).mark_viewed(kind, record_id)


@router.get("/items")
async def list_items(
    actor: CurrentActor,
    session: DbSession,
    subject_id: Annotated[uuid.UUID | None, Query()] = None,
    account_id: Annotated[uuid.UUID | None, Query()] = None,
    lead_id: Annotated[uuid.UUID | None, Query()] = None,
    contact_id: Annotated[uuid.UUID | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1)] = 20,
) -> dict[str, Any]:
    """A subject's news, a page at a time (the service caps `page_size` at 50)."""
    return await ResearchService(session, actor).items(
        subject_id=subject_id, account_id=account_id, lead_id=lead_id,
        contact_id=contact_id, page=page, page_size=page_size,
    )


@router.post(
    "/follow",
    dependencies=[Depends(rate_limit_per_actor("research-follow", limit=20))],
)
async def follow(actor: CurrentActor, session: DbSession, body: FollowRequest) -> dict[str, Any]:
    """Follow a company (name or website) or a person (LinkedIn page); a match
    joins the record, otherwise it is followed-only until someone adds it."""
    return subject_dict(await ResearchService(session, actor).follow(body.query))


@router.patch("/subjects/{subject_id}")
async def patch_subject(
    actor: CurrentActor, session: DbSession, subject_id: uuid.UUID, body: SubjectPatch
) -> dict[str, Any]:
    """"Also competitors": follow the competitors research names for this company."""
    subject = await ResearchService(session, actor).set_follow_competitors(
        subject_id, body.follow_competitors
    )
    return subject_dict(subject)


@router.post("/subjects/{subject_id}/join")
async def join_subject(
    actor: CurrentActor, session: DbSession, subject_id: uuid.UUID, body: JoinRequest
) -> dict[str, Any]:
    """Join a followed-only subject to the account or contact just made from it
    (Add as an account / Add as a contact). Not joining is an answer, with a
    plain reason, not an error."""
    return await ResearchService(session, actor).join_subject(
        subject_id, body.kind, body.record_id
    )


@router.delete(
    "/follow/{subject_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None
)
async def unfollow(actor: CurrentActor, session: DbSession, subject_id: uuid.UUID) -> None:
    """Stop following; a followed-only person's research is removed with it."""
    await ResearchService(session, actor).unfollow(subject_id)


@router.get("/following/items")
async def following_items(
    actor: CurrentActor, session: DbSession,
    filter: Annotated[str, Query()] = "all",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1)] = 20,
) -> dict[str, Any]:
    """The Following feed (the service caps `page_size` at 50)."""
    return await ResearchWatchService(session, actor).feed(
        filter=filter, page=page, page_size=page_size
    )


@router.get("/following/companies")
async def following_companies(
    actor: CurrentActor, session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1)] = 20,
) -> dict[str, Any]:
    return await ResearchWatchService(session, actor).companies(page=page, page_size=page_size)


@router.get("/accounts/status")
async def account_status(
    actor: CurrentActor, session: DbSession,
    ids: Annotated[str, Query(description="Comma-separated account ids (at most 200)")],
) -> dict[str, Any]:
    """Followed / watched, per account — the pill after an account's name.
    Accounts that are neither (or that this actor cannot open) are absent."""
    account_ids = parse_csv_uuid(ids, "ids") or []
    return {"items": await ResearchWatchService(session, actor).account_status(account_ids)}


@router.get("/following/people")
async def following_people(
    actor: CurrentActor, session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1)] = 20,
) -> dict[str, Any]:
    return await ResearchWatchService(session, actor).people(page=page, page_size=page_size)


@router.get("/spend")
async def spend(
    actor: CurrentActor, session: DbSession,
    cut: Annotated[str, Query(pattern="^(company|agent|service)$")] = "company",
    days: Annotated[int, Query(ge=1, le=366)] = 30,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1)] = 20,
) -> dict[str, Any]:
    """What research cost, by company, agent or service — leadership only
    (403 with a reason for anyone else)."""
    await ResearchService(session, actor)._require_enabled()
    return await ResearchLedgerService(session, actor).spend_page(
        cut=cut, days=days, page=page, page_size=page_size
    )
