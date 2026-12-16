"""Audit history routes — READ-ONLY.

Two surfaces over one reader:

  * `GET /audit/record` — one record's history. Visibility is INHERITED from the
    record: the service resolves it through the entity's own `get()`, so an id
    outside the actor's org / region / partner scope is a 404 before any audit
    row is read. Deliberately NOT role-gated beyond that — whoever can open the
    record can see what happened to it, because a hidden history recreates the
    "why did this change?" mystery this feature exists to remove.

  * `GET /audit` — the organisation-wide log. Admin-only (enforced in the
    service, not here, so the API and any future caller share one gate).

Both return rows that are already humanized and id-resolved. Nothing downstream
needs to know that `context` has five shapes or that owner changes store UUIDs.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query

from src.core.deps import CurrentActor, DbSession
from src.schemas.common import PaginatedResponse
from src.services import audit_rules as rules
from src.services.audit_read_service import AuditReadService

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


def _page(items: list[dict[str, Any]], total: int, limit: int, offset: int):
    """`PaginatedResponse` speaks page/page_size; this reader pages by
    limit/offset (a "load older" list, not a numbered grid). Convert once here
    rather than inventing a third pagination shape."""
    return PaginatedResponse[dict](
        items=items,
        total=total,
        page=(offset // limit) + 1 if limit else 1,
        page_size=limit,
    )


@router.get("/record", response_model=PaginatedResponse[dict])
async def record_history(
    actor: CurrentActor,
    session: DbSession,
    entity_type: Annotated[str, Query(description="accounts | leads | opportunities | contacts")],
    entity_id: Annotated[uuid.UUID, Query()],
    include_system: Annotated[bool, Query(
        description="Include sync/agent bookkeeping. Off by default: CLM status "
                    "polling alone is ~68% of a deal's rows.",
    )] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """One record's change history, newest first, with direct-child events
    (proposals + approvals on a deal, contacts on an account) rolled up."""
    items, total = await AuditReadService(session, actor).for_record(
        entity_type=entity_type,
        entity_id=entity_id,
        include_system=include_system,
        limit=limit,
        offset=offset,
    )
    return _page(items, total, limit, offset)


@router.get("/actions", response_model=list[dict])
async def action_facets(actor: CurrentActor, session: DbSession) -> list[dict[str, Any]]:
    """Distinct actions present in this org, with counts — so the global filter
    offers what exists rather than every action the codebase can emit."""
    return await AuditReadService(session, actor).action_facets()


@router.get("", response_model=PaginatedResponse[dict])
async def global_log(
    actor: CurrentActor,
    session: DbSession,
    entity_type: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    action: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    user_id: Annotated[str | None, Query(description="One value or comma-list.")] = None,
    entity_id: Annotated[uuid.UUID | None, Query(description="Narrow to one record.")] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    include_system: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """The organisation-wide audit log. org_admin / super_admin only.

    `auth.*` and `email.*` rows are excluded in the service: they carry email
    addresses and identity-provider ids, and belong to a security log with a
    different audience, not to StaffMind record history.
    """
    from src.routers._filters import parse_csv_str, parse_csv_uuid

    items, total = await AuditReadService(session, actor).global_log(
        entity_types=parse_csv_str(entity_type),
        actions=parse_csv_str(action),
        user_ids=parse_csv_uuid(user_id, "user_id"),
        entity_id=entity_id,
        date_from=date_from,
        date_to=date_to,
        include_system=include_system,
        limit=limit,
        offset=offset,
    )
    return _page(items, total, limit, offset)


@router.get("/entity-types", response_model=list[dict])
async def entity_types(actor: CurrentActor, session: DbSession) -> list[dict[str, str]]:
    """The entity types the global filter may offer. Static, but served so the
    UI cannot drift from `STAFFMIND_ENTITY_TYPES`."""
    _ = (actor, session)
    # One labeller for entity types (rules.entity_type_label), so the filter
    # dropdown, the screen and the export cannot disagree about what a table
    # is called.
    return [
        {"value": e, "label": rules.entity_type_label(e) + "s"}
        for e in rules.STAFFMIND_ENTITY_TYPES
    ]
