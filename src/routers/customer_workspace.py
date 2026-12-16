"""Customer Workspace HTTP surface (MVP-4).

The one canonical, read-only, account-level customer operating system:
`/{account_id}` composes the full workspace (contract, onboarding, health,
renewal, expansion, timeline, memory, recommendations); `/{account_id}/memory`
is the consolidated customer memory; `/portfolio` and `/briefing` are the
leadership surfaces (customers needing attention, renewals, expansion — gated
in the service). Composition only; no store, no revenue re-derivation.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter

from src.core.deps import CurrentActor, DbSession
from src.services.customer_workspace_service import CustomerWorkspaceService

router = APIRouter(prefix="/api/v1/customer-workspace", tags=["customer-workspace"])


@router.get("/portfolio")
async def portfolio(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return await CustomerWorkspaceService(session, actor).portfolio()


@router.get("/briefing")
async def briefing(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return await CustomerWorkspaceService(session, actor).briefing()


@router.get("/{account_id}")
async def workspace(
    account_id: uuid.UUID, actor: CurrentActor, session: DbSession
) -> dict[str, Any]:
    return await CustomerWorkspaceService(session, actor).workspace(account_id)


@router.get("/{account_id}/memory")
async def memory(
    account_id: uuid.UUID, actor: CurrentActor, session: DbSession
) -> dict[str, Any]:
    return await CustomerWorkspaceService(session, actor).memory(account_id)
