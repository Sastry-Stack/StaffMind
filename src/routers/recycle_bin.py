"""Recycle-bin routes — list soft-deleted business records, and restore one.

Makes good on what every delete dialog in the product already promises
("recoverable by an admin; nothing is permanently erased"). Before this, the
restore capability existed only as `bulk_restore` on each service, with nothing
listing a deleted record, so recovery required someone calling the API by hand.

Thin over RecycleBinService: no scoping, gating or restore logic lives here.
Role gating is enforced in the service (manager+), and Iron Rule 4 comes from
each entity's own scoped read, so a region-scoped manager sees only their
region's deleted records.

The ONE hard delete in the product lives here (`DELETE /{entity}/{record_id}`),
and only here: admin-only, only on a record already soft-deleted, refused by the
database where it would orphan realized revenue. Everywhere else rule 13 holds —
purging a won opportunity in one step would orphan forecast rows and actuals.

Documents joined the bin on 2026-12-09, alongside widening who may delete one.
That tab is admin-only (see `ADMIN_ONLY_ENTITIES`), and purging a document is
the only path in the product that removes a real file's bytes.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query

from src.core.deps import CurrentActor, DbSession
from src.services.recycle_bin_service import ENTITIES, RecycleBinService

router = APIRouter(prefix="/api/v1/recycle-bin", tags=["recycle-bin"])


@router.get("/counts")
async def recycle_bin_counts(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    """How many deleted records each entity holds — the UI's tab badges."""
    return {"counts": await RecycleBinService(session, actor).counts()}


@router.get("")
async def list_deleted(
    actor: CurrentActor,
    session: DbSession,
    entity: str = Query(..., description=f"One of: {', '.join(ENTITIES)}"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """Soft-deleted rows of one entity, newest deletion first.

    `entity` is required rather than defaulted: an admin opening a recycle bin is
    always looking for a particular kind of record, and a silent default would
    make an empty result ambiguous ("no deleted leads" vs "wrong tab").
    """
    return await RecycleBinService(session, actor).list_deleted(
        entity=entity, limit=limit, offset=offset
    )


@router.delete("/{entity}/{record_id}", status_code=200)
async def purge(
    actor: CurrentActor, session: DbSession, entity: str, record_id: uuid.UUID
) -> dict[str, Any]:
    """PERMANENTLY delete a record already in the recycle bin. Irreversible.

    The governed exception to soft-delete-only (CLAUDE.md rule 13), so an org can
    stop carrying data it no longer wants. Admin-only, and only for a record
    already soft-deleted — a purge is always a second, deliberate decision.

    Refused where the database says the row still anchors something that must not
    be orphaned: realized revenue (revenue_actuals is RESTRICT), or an account
    that still holds contacts or opportunities. Owned children cascade, which is
    what makes the removal complete. The audit row is written first and survives,
    because audit_logs holds no foreign key to these tables.
    """
    return await RecycleBinService(session, actor).purge(
        entity=entity, record_id=record_id
    )


@router.post("/{entity}/{record_id}/restore", status_code=200)
async def restore(
    actor: CurrentActor, session: DbSession, entity: str, record_id: uuid.UUID
) -> dict[str, Any]:
    """Undo a soft-delete. 404 when there is nothing restorable at that id —
    out of scope, already restored, or never existed all mean the same thing to
    the caller, and saying so beats reporting a success that did nothing."""
    await RecycleBinService(session, actor).restore(entity=entity, record_id=record_id)
    return {"status": "restored", "entity": entity, "id": str(record_id)}
