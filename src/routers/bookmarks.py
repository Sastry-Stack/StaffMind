"""Personal bookmarks — pin records for the top-nav quick-access menu.

Strictly self-scoped (the owner is always the actor):
  GET    /api/v1/bookmarks     — my bookmarks (newest first)
  POST   /api/v1/bookmarks     — add/refresh (idempotent on the record)
  DELETE /api/v1/bookmarks     — remove by ?entity_type=&entity_id= (idempotent)
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, status

from src.core.deps import CurrentActor, DbSession
from src.models.bookmark import Bookmark
from src.schemas.bookmark import BookmarkCreate
from src.services.bookmark_service import BookmarkService

router = APIRouter(prefix="/api/v1/bookmarks", tags=["bookmarks"])


def _serialize(b: Bookmark) -> dict[str, Any]:
    return {
        "id": str(b.id),
        "entity_type": b.entity_type,
        "entity_id": str(b.entity_id),
        "label": b.label,
        "created_at": b.created_at.isoformat() if b.created_at else None,
    }


@router.get("")
async def list_my_bookmarks(session: DbSession, actor: CurrentActor) -> dict[str, Any]:
    svc = BookmarkService(session, actor)
    rows = await svc.list_mine()
    return {"items": [_serialize(b) for b in rows]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_bookmark(
    session: DbSession, actor: CurrentActor, body: BookmarkCreate
) -> dict[str, Any]:
    svc = BookmarkService(session, actor)
    row = await svc.add(entity_type=body.entity_type, entity_id=body.entity_id, label=body.label)
    await session.commit()
    return _serialize(row)


@router.delete("", status_code=status.HTTP_200_OK)
async def remove_bookmark(
    session: DbSession,
    actor: CurrentActor,
    entity_type: Annotated[str, Query()],
    entity_id: Annotated[uuid.UUID, Query()],
) -> dict[str, Any]:
    svc = BookmarkService(session, actor)
    removed = await svc.remove(entity_type=entity_type, entity_id=entity_id)
    await session.commit()
    return {"removed": removed}
