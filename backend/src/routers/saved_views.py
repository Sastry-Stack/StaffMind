
from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, status

from src.core.deps import CurrentActor, DbSession
from src.models.saved_view import SavedView
from src.schemas.saved_view import SavedViewCreate, SavedViewUpdate
from pydantic import BaseModel, Field

from src.services.saved_view_service import SavedViewService

router = APIRouter(prefix="/api/v1/saved-views", tags=["saved-views"])


async def _fresh(session: DbSession, v: SavedView) -> SavedView:
    await session.refresh(v)
    return v


def _serialize(v: SavedView) -> dict[str, Any]:
    return {
        "id": str(v.id),
        "entity": v.entity,
        "name": v.name,
        "payload": v.payload or {},
        "is_default": bool(v.is_default),
        "created_at": v.created_at.isoformat() if v.created_at else None,
        "updated_at": v.updated_at.isoformat() if v.updated_at else None,
    }


@router.get("")
async def list_my_views(
    session: DbSession,
    actor: CurrentActor,
    entity: Annotated[str, Query(description="Grid key, e.g. 'opportunities'.")],
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    rows = await svc.list_visible(entity=entity)
    return {"items": [
        {
            "id": str(r["id"]),
            "entity": r["entity"],
            "name": r["name"],
            "payload": r["payload"] or {},
            "is_default": bool(r["is_default"]),
            "visibility": r["visibility"],
            "is_mine": r["is_mine"],
            "owner_name": r["owner_name"],
        }
        for r in rows
    ]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def save_view(
    session: DbSession, actor: CurrentActor, body: SavedViewCreate
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    row = await svc.save(
        entity=body.entity,
        name=body.name,
        payload=body.payload.model_dump(mode="json"),
        is_default=body.is_default,
    )
    await session.commit()
    return _serialize(await _fresh(session, row))


@router.patch("/{view_id}")
async def update_view(
    session: DbSession,
    actor: CurrentActor,
    view_id: uuid.UUID,
    body: SavedViewUpdate,
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    row = await svc.update(
        view_id,
        name=body.name,
        payload=body.payload.model_dump(mode="json") if body.payload else None,
        is_default=body.is_default,
    )
    await session.commit()
    return _serialize(await _fresh(session, row))


@router.delete("/{view_id}")
async def delete_view(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    removed = await svc.delete(view_id)
    await session.commit()
    return {"removed": removed}


class ShareViewBody(BaseModel):

    visibility: Literal["private", "org", "users"]
    user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)


class RecipientFlagBody(BaseModel):
    on: bool = True


@router.get("/{view_id}/shares")
async def list_view_shares(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    return {"items": [
        {"user_id": str(s["user_id"]), "name": s["name"]}
        for s in await svc.list_shares(view_id)
    ]}


@router.put("/{view_id}/shares")
async def set_view_shares(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID,
    body: ShareViewBody,
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    view = await svc.set_shares(
        view_id, visibility=body.visibility, user_ids=body.user_ids,
    )
    await session.commit()
    return _serialize(await _fresh(session, view))


@router.get("/{view_id}/share-count")
async def view_share_count(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    return {"count": await svc.shared_with_count(view_id)}


@router.post("/{view_id}/my-default")
async def set_my_default_view(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID,
    body: RecipientFlagBody,
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    await svc.set_my_default(view_id, on=body.on)
    await session.commit()
    return {"ok": True}


@router.post("/{view_id}/hide")
async def hide_view(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID,
    body: RecipientFlagBody,
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    await svc.hide(view_id, hidden=body.on)
    await session.commit()
    return {"ok": True}


@router.post("/{view_id}/duplicate", status_code=status.HTTP_201_CREATED)
async def duplicate_view(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID
) -> dict[str, Any]:
    svc = SavedViewService(session, actor)
    copy = await svc.duplicate(view_id)
    await session.commit()
    return _serialize(await _fresh(session, copy))
