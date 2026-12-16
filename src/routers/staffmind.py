"""Ask StaffMind HTTP surface (MISSION-003).

Sessions are strictly personal; every factual answer is citation-validated;
actions execute only through the Action Execution Engine on explicit
confirmation. Available to every authenticated user, self-scoped — the old
rep-gating inversion (F-04) ends here.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.core.rate_limit import rate_limit_per_actor
from src.services.ask_staffmind_service import AskStaffMindService

router = APIRouter(prefix="/api/v1/ask-staffmind", tags=["ask-staffmind"])


class TurnRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


def _session_out(s: Any) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "title": s.title,
        "anchors": s.anchors or {},
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


def _message_out(m: Any) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "session_id": str(m.session_id),
        "role": m.role,
        "content": m.content,
        "citations": m.citations or [],
        "tool_trace": m.tool_trace,
        "proposed_action": m.proposed_action,
        "action_intent_id": str(m.action_intent_id) if m.action_intent_id else None,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
async def create_session(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return _session_out(await AskStaffMindService(session, actor).create_session())


@router.get("/sessions")
async def list_sessions(actor: CurrentActor, session: DbSession) -> list[dict[str, Any]]:
    return [_session_out(s) for s in await AskStaffMindService(session, actor).list_sessions()]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_session(
    actor: CurrentActor, session: DbSession, session_id: uuid.UUID
) -> None:
    """Delete one of the caller's own conversations (self-scoped)."""
    await AskStaffMindService(session, actor).delete_session(session_id)


@router.get("/sessions/{session_id}/messages")
async def get_messages(
    actor: CurrentActor, session: DbSession, session_id: uuid.UUID
) -> list[dict[str, Any]]:
    return [
        _message_out(m)
        for m in await AskStaffMindService(session, actor).get_messages(session_id)
    ]


@router.post(
    "/sessions/{session_id}/messages",
    # Each turn can trigger a multi-turn real-model agent run. Throttle bursts
    # so the chat surface can't be a cost / DoS lane (defense-in-depth with the
    # org AI-budget pre-flight in the service). Fails open if Redis is down.
    dependencies=[Depends(rate_limit_per_actor("staffmind-turn", limit=30))],
)
async def send_message(
    actor: CurrentActor, session: DbSession, session_id: uuid.UUID, body: TurnRequest
) -> dict[str, Any]:
    msg = await AskStaffMindService(session, actor).turn(session_id, user_text=body.text)
    return _message_out(msg)


@router.post("/messages/{message_id}/confirm-action")
async def confirm_action(
    actor: CurrentActor, session: DbSession, message_id: uuid.UUID
) -> dict[str, Any]:
    return await AskStaffMindService(session, actor).confirm_action(message_id)
