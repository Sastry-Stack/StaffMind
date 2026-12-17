
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query, Response, status

from src.core.deps import CurrentActor, DbSession
from src.services.notification_service import NotificationService

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


def _serialize(n: Any) -> dict[str, Any]:
    return {
        "id": str(n.id),
        "title": n.title,
        "body": n.body,
        "channel": n.channel.value,
        "status": n.status.value,
        "linked_entity_type": n.linked_entity_type,
        "linked_entity_id": str(n.linked_entity_id) if n.linked_entity_id else None,
        "created_at": n.created_at.isoformat() if n.created_at else None,
        "read_at": n.read_at.isoformat() if n.read_at else None,
    }


@router.get("")
async def list_my_notifications(
    session: DbSession,
    actor: CurrentActor,
    limit: int = Query(default=20, ge=1, le=100),
    unread_only: bool = Query(default=False),
) -> dict[str, Any]:
    svc = NotificationService(session, actor)
    rows = await svc.list_mine(limit=limit, unread_only=unread_only)
    unread = sum(1 for n in rows if n.status.value != "read")
    return {"items": [_serialize(n) for n in rows], "unread_count": unread}


@router.post("/{notification_id}/read")
async def mark_notification_read(
    notification_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
) -> dict[str, Any]:
    svc = NotificationService(session, actor)
    n = await svc.mark_read(notification_id)
    return _serialize(n)


@router.post("/read-all")
async def mark_all_notifications_read(
    session: DbSession,
    actor: CurrentActor,
) -> dict[str, int]:
    svc = NotificationService(session, actor)
    count = await svc.mark_all_read()
    return {"marked_read": count}


@router.delete("/{notification_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def dismiss_notification(
    notification_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
) -> Response:
    svc = NotificationService(session, actor)
    await svc.dismiss(notification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
