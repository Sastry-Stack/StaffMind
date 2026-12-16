"""Saved list views — personal, per-grid filter + column sets.

Strictly self-scoped (the owner is always the actor):
  GET    /api/v1/saved-views?entity=opportunities  — my views for that grid
  POST   /api/v1/saved-views                       — save (idempotent on name)
  PATCH  /api/v1/saved-views/{id}                  — rename / re-save / default
  DELETE /api/v1/saved-views/{id}                  — remove (idempotent)

No role gate: these are the user's own shortcuts, like bookmarks. Tenant scope
and owner scope are both enforced in `SavedViewService` on every statement, so
another user's view is not merely forbidden — it is not in the result set, and a
missing id and someone else's id are indistinguishable 404s.
"""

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
    """Reload the row before serialising it, in the ASYNC context.

    `updated_at` carries `onupdate=func.now()` (src/db/base.py) — a SERVER-side
    expression, so after an UPDATE its new value exists only in the database and
    SQLAlchemy expires the attribute to be re-fetched on next access. Reading it
    from a sync serialiser therefore attempts async IO from a sync frame and
    raises MissingGreenlet, which surfaced as a 500 on every PATCH (and on a POST
    that overwrote an existing view — the upsert branch is also an UPDATE).

    INSERT does not hit this: server defaults come back via RETURNING in the same
    flush, which is exactly why the create path passed while the update path did
    not, and why service-level tests could not see it — the service never
    serialises.
    """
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
    # `list_visible`, not `list_mine`: mine PLUS anything shared with me.
    # Returns dicts rather than models because three of the facts the picker
    # needs are not columns on SavedView - is it mine, who owns it, and my
    # EFFECTIVE default, which for a shared view lives in the recipient's own
    # preference row.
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
    """Save a view. Overwrites the view of the same name — see the service for
    why that is the right behaviour rather than a duplicate-name error."""
    svc = SavedViewService(session, actor)
    row = await svc.save(
        entity=body.entity,
        name=body.name,
        # Dumped through the validated model, so only known keys reach the
        # column — `mode="json"` because a date must land in JSONB as a string.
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


# ─── Sharing (2026-11-18) ───────────────────────────────────────────────────
#
# The list endpoint above now returns shared views as well as my own, so these
# are the verbs that make that set change. Three of them are the OWNER's
# (share, see who holds it, count before deleting) and two are the
# RECIPIENT's (make it my default, hide it) — a split the service enforces by
# routing every owner verb through `_get_mine`.


class ShareViewBody(BaseModel):
    """The whole sharing state, not a diff.

    The dialog sends what it wants to be true, so re-opening it and pressing
    Share again is a no-op rather than a second set of rows. A diff API would
    put the burden of reconciling on the client, which is where it gets out of
    step.
    """

    visibility: Literal["private", "org", "users"]
    user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)


class RecipientFlagBody(BaseModel):
    on: bool = True


@router.get("/{view_id}/shares")
async def list_view_shares(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID
) -> dict[str, Any]:
    """Who this view is shared with. OWNER ONLY.

    Deliberately not readable by a recipient: that somebody ELSE also holds
    this view is the owner's business, and a list of colleagues is not a fact
    every reader of a shared filter set needs.
    """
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
    """Share a view, change who holds it, or stop sharing it. OWNER ONLY."""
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
    """How many people hold this view, so a delete confirmation can SAY so.

    `-1` means the whole organization. The caller words it; this does not
    guess at a headcount it has no business knowing.
    """
    svc = SavedViewService(session, actor)
    return {"count": await svc.shared_with_count(view_id)}


@router.post("/{view_id}/my-default")
async def set_my_default_view(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID,
    body: RecipientFlagBody,
) -> dict[str, Any]:
    """Make a view MY default — including one somebody else owns.

    Writes to my own preference row, never the owner's `is_default`, so
    adopting a colleague's view does not change what they see.
    """
    svc = SavedViewService(session, actor)
    await svc.set_my_default(view_id, on=body.on)
    await session.commit()
    return {"ok": True}


@router.post("/{view_id}/hide")
async def hide_view(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID,
    body: RecipientFlagBody,
) -> dict[str, Any]:
    """Drop a shared view from MY list without asking the owner to revoke it."""
    svc = SavedViewService(session, actor)
    await svc.hide(view_id, hidden=body.on)
    await session.commit()
    return {"ok": True}


@router.post("/{view_id}/duplicate", status_code=status.HTTP_201_CREATED)
async def duplicate_view(
    session: DbSession, actor: CurrentActor, view_id: uuid.UUID
) -> dict[str, Any]:
    """Copy a view I can see into one I own, so I can change it.

    This is what a recipient does instead of editing: co-editing a filter set
    means merge conflicts over somebody else's work, and "give me that, now
    let me tweak mine" is what people actually want.
    """
    svc = SavedViewService(session, actor)
    copy = await svc.duplicate(view_id)
    await session.commit()
    return _serialize(await _fresh(session, copy))
