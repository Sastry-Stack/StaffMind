"""Mission Control HTTP surface (MISSION-007). Composition only —
leadership-gated; every block is a specialist's verbatim output."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from src.core.deps import CurrentActor, DbSession
from src.services.mission_control_service import MissionControlService

router = APIRouter(prefix="/api/v1/mission-control", tags=["mission-control"])


@router.get("")
async def briefing(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return await MissionControlService(session, actor).briefing()
