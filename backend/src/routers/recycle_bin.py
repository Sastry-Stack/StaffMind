
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query

from src.core.deps import CurrentActor, DbSession
from src.services.recycle_bin_service import ENTITIES, RecycleBinService

router = APIRouter(prefix="/api/v1/recycle-bin", tags=["recycle-bin"])


@router.get("/counts")
async def recycle_bin_counts(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return {"counts": await RecycleBinService(session, actor).counts()}


@router.get("")
async def list_deleted(
    actor: CurrentActor,
    session: DbSession,
    entity: str = Query(..., description=f"One of: {', '.join(ENTITIES)}"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    return await RecycleBinService(session, actor).list_deleted(
        entity=entity, limit=limit, offset=offset
    )


@router.delete("/{entity}/{record_id}", status_code=200)
async def purge(
    actor: CurrentActor, session: DbSession, entity: str, record_id: uuid.UUID
) -> dict[str, Any]:
    return await RecycleBinService(session, actor).purge(
        entity=entity, record_id=record_id
    )


@router.post("/{entity}/{record_id}/restore", status_code=200)
async def restore(
    actor: CurrentActor, session: DbSession, entity: str, record_id: uuid.UUID
) -> dict[str, Any]:
    await RecycleBinService(session, actor).restore(entity=entity, record_id=record_id)
    return {"status": "restored", "entity": entity, "id": str(record_id)}
