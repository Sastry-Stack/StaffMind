"""MVP-1 Wave A — the post-Won chain on real Postgres.

A hard close-won must (a) activate the account (PROSPECT → ACTIVE_CUSTOMER),
(b) create the sales→CS handoff through the engine, and (c) accept a
system_authority bypass so the CLM-executed path can hard-close without the
sales-manager gate (the executed contract IS the authority). Provisional
wins do none of this. The normal manager gate is unchanged.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import PermissionDenied
from src.models.account import Account, AccountStatus
from src.models.customer_success_handoff import CustomerSuccessHandoff
from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="WA", code=f"WA-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _open_opp(session, actor_for, w, offering):
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Won-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("300000"),
        probability_pct=60,
        has_promise=True,
    )


async def _account_status(session, account_id):
    return (
        await session.execute(
            select(Account.account_status).where(Account.id == account_id)
        )
    ).scalar_one()


@pytest.mark.asyncio
async def test_hard_won_activates_account_and_creates_cs_handoff(
    session, seeded_world, actor_for
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)
    assert await _account_status(session, w.account_a1.id) == AccountStatus.PROSPECT

    # Manager hard-closes with a governed won-exception + evidence (RD §C.2).
    await OpportunityService(session, actor_for(w.user_exec_a)).close_won(
        opp.id, provisional=False, reasons=["signed"],
        won_exception_reason="customer_paper",
        evidence_ref="Signed order form #A1",
    )

    assert await _account_status(session, w.account_a1.id) == AccountStatus.ACTIVE_CUSTOMER
    handoff = (
        await session.execute(
            select(CustomerSuccessHandoff).where(
                CustomerSuccessHandoff.opportunity_id == opp.id
            )
        )
    ).scalars().first()
    assert handoff is not None
    assert handoff.account_id == w.account_a1.id
    assert handoff.from_owner_user_id == w.user_rep_a1.id


@pytest.mark.asyncio
async def test_provisional_win_does_not_activate_or_handoff(
    session, seeded_world, actor_for
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)

    # Owner-level provisional win.
    await OpportunityService(session, actor_for(w.user_rep_a1)).close_won(
        opp.id, provisional=True
    )

    assert await _account_status(session, w.account_a1.id) == AccountStatus.PROSPECT
    handoffs = (
        await session.execute(
            select(CustomerSuccessHandoff).where(
                CustomerSuccessHandoff.opportunity_id == opp.id
            )
        )
    ).scalars().all()
    assert handoffs == []


@pytest.mark.asyncio
async def test_system_authority_bypasses_manager_gate(
    session, seeded_world, actor_for
):
    """A non-manager cannot hard-close normally, but the CLM-executed path
    (system_authority) can — the executed contract is the authority."""
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)

    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep_svc.close_won(opp.id, provisional=False)

    # Same rep, but carrying CLM-executed authority → allowed.
    won = await rep_svc.close_won(
        opp.id, provisional=False, system_authority="clm_executed"
    )
    assert won.close_outcome == CloseOutcome.WON
    assert await _account_status(session, w.account_a1.id) == AccountStatus.ACTIVE_CUSTOMER
