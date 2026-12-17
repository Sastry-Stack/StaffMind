
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter

from src.core.deps import CurrentActor, DbSession
from src.services.opportunity_workspace_service import OpportunityWorkspaceService

router = APIRouter(prefix="/api/v1/opportunities", tags=["opportunity-workspace"])


@router.get("/{opportunity_id}/workspace")
async def get_workspace(
    actor: CurrentActor, session: DbSession, opportunity_id: uuid.UUID
) -> dict[str, Any]:
    return await OpportunityWorkspaceService(session, actor).workspace(opportunity_id)
