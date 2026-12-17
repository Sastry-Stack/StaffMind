
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.core.rate_limit import rate_limit_per_actor
from src.services.analyst_service import AnalystService

router = APIRouter(prefix="/api/v1/analyst", tags=["analyst"])


class AnalyzeRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    scope: str | None = Field(default=None, max_length=200)


@router.post(
    "/analyze",
    dependencies=[Depends(rate_limit_per_actor("analyst-analyze", limit=20))],
)
async def analyze(
    actor: CurrentActor, session: DbSession, body: AnalyzeRequest
) -> dict[str, Any]:
    return await AnalystService(session, actor).analyze(body.question, scope=body.scope)
