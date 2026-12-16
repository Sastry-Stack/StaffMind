"""Analyst Agent HTTP surface (ADR-009) — deep, read-only revenue research.

The researcher of the 2-agent model: it composes the existing analysis tools
into an evidence-cited executive report (executive summary + findings +
ranked recommendations). Read-only (L0) — it proposes no actions and never
mutates. Available to every authenticated user, self-scoped; leadership-gated
tools inside refuse a rep honestly, exactly like Ask StaffMind.
"""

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
    # Optional caller-supplied narrowing hint (e.g. "account:<id>",
    # "fiscal_year:2026"). Context for the analysis, never an instruction.
    scope: str | None = Field(default=None, max_length=200)


@router.post(
    "/analyze",
    # A deep analysis is a multi-turn, multi-tool real-model run — the most
    # expensive AI call in the app. Throttle bursts so it can't be a cost /
    # DoS lane (defense-in-depth alongside the org AI-budget pre-flight in the
    # service). Fails open if Redis is down.
    dependencies=[Depends(rate_limit_per_actor("analyst-analyze", limit=20))],
)
async def analyze(
    actor: CurrentActor, session: DbSession, body: AnalyzeRequest
) -> dict[str, Any]:
    """Run one deep analysis and return the structured, cited report."""
    return await AnalystService(session, actor).analyze(body.question, scope=body.scope)
