"""Salesperson hand-off routes — V&R § 3.2 SC #9.

Powers the "Handoff" affordance on Settings → Sales Pairings (and any
admin "user departing" workflow). Bulk-reassigns the leaving rep's
owned accounts, open opportunities, and open leads to a successor.

Iron Rule 4: role-gated inside the service layer; tenancy via actor.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.services.handoff_service import HandoffService

router = APIRouter(prefix="/api/v1/users", tags=["handoff"])


class HandoffRequest(BaseModel):
    to_user_id: uuid.UUID
    include_open_leads: bool = Field(default=True)
    include_open_opps: bool = Field(default=True)
    include_accounts: bool = Field(default=True)


class HandoffResponse(BaseModel):
    accounts_transferred: int
    opportunities_transferred: int
    leads_transferred: int


@router.post(
    "/{from_user_id}/handoff",
    response_model=HandoffResponse,
)
async def handoff_user_ownership(
    actor: CurrentActor,
    session: DbSession,
    from_user_id: uuid.UUID,
    payload: HandoffRequest,
) -> HandoffResponse:
    """Bulk-reassign every owned account / open opp / open lead from
    `from_user_id` to `to_user_id` in a single transaction. Writes a
    per-entity ``handoff`` audit row so the successor inherits a full
    in-system history (V&R § 3.2 SC #9).

    Role-gated to sales_leader / sales_manager / admin / org_admin /
    super_admin inside the service layer.
    """
    svc = HandoffService(session, actor)
    counts = await svc.transfer_all_ownership(
        from_user_id=from_user_id,
        to_user_id=payload.to_user_id,
        include_open_leads=payload.include_open_leads,
        include_open_opps=payload.include_open_opps,
        include_accounts=payload.include_accounts,
    )
    return HandoffResponse(**counts)
