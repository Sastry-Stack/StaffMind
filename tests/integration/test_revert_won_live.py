"""Governed Won-correction — the missing lifecycle verb.

A mis-booked win is a fact of real sales ops; without a governed unwind the
book is permanently wrong (or fixed by DB surgery). `revert_won` mirrors
`reopen_closed_lost` (same home, same conventions) and coherently unwinds
the close_won cascade:

  * hard revert is manager+; a rep may revert their OWN provisional mark
    (symmetry: who could create it may correct it);
  * a CLM/contract-backed win is IRREVERTIBLE from StaffMind — the executed
    contract is the authority; disputes belong in the CLM;
  * a win with recorded actuals is blocked — realized revenue can't be
    un-won; resolve the actuals ledger first;
  * account activation is reversed ONLY when this win was its only basis;
  * the CS handoff is withdrawn; forecast state resets to neutral so a
    reverted deal never re-inflates weighted pipeline at 100%;
  * everything audited with the prior state.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict, PermissionDenied, Validation
from src.models.account import AccountStatus
from src.models.audit_log import AuditLog
from src.models.customer_success_handoff import CustomerSuccessHandoff
from src.models.opportunity import CloseOutcome, OppStage
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="RW", code=f"RW-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager_a1(session, seeded_world):
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="A1", role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


async def _open_opp(session, actor_for, w, offering, *, account=None):
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"RW-{uuid.uuid4().hex[:6]}",
        account_id=(account or w.account_a1).id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("150000"),
        probability_pct=60,
        has_promise=True,
    )


async def _hard_win(session, actor_for, w, offering, manager, *, account=None):
    opp = await _open_opp(session, actor_for, w, offering, account=account)
    return await OpportunityService(session, actor_for(manager)).close_won(
        opp.id,
        provisional=False,
        reasons=["PO received"],
        won_exception_reason="customer_paper",
        evidence_ref="signed PO #123",
    )


@pytest.mark.asyncio
async def test_manager_reverts_hard_win_and_cascade_unwinds(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    w = seeded_world
    assert w.account_a1.account_status == AccountStatus.PROSPECT
    opp = await _hard_win(session, actor_for, w, offering_a, manager_a1)
    await session.refresh(w.account_a1)
    assert w.account_a1.account_status == AccountStatus.ACTIVE_CUSTOMER
    handoff = (
        await session.execute(
            select(CustomerSuccessHandoff).where(
                CustomerSuccessHandoff.opportunity_id == opp.id
            )
        )
    ).scalars().first()
    assert handoff is not None

    reverted = await OpportunityService(session, actor_for(manager_a1)).revert_won(
        opp.id, reason="Booked against the wrong deal — duplicate of OPP-XYZ"
    )
    assert reverted.close_outcome is None
    assert reverted.close_outcome_at is None
    assert reverted.stage == OppStage.CLOSING
    # Multi-valued since 0058: cleared means an EMPTY LIST, not NULL — the
    # column is NOT NULL, so `is None` would never hold again.
    assert reverted.closed_won_reasons == []
    assert reverted.closed_won_notes is None
    # Forecast state resets to neutral — never a silent 100% open deal.
    assert reverted.probability_pct == 0
    assert reverted.has_promise is False

    # Account flips back — this win was its only basis.
    await session.refresh(w.account_a1)
    assert w.account_a1.account_status == AccountStatus.PROSPECT

    # CS handoff withdrawn.
    handoff2 = (
        await session.execute(
            select(CustomerSuccessHandoff).where(
                CustomerSuccessHandoff.opportunity_id == opp.id
            )
        )
    ).scalars().first()
    assert handoff2 is None

    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == opp.id,
                AuditLog.action == "opportunity.won_reverted",
            )
        )
    ).scalars().first()
    assert audit is not None
    assert audit.context.get("prior_close_outcome") == "won"
    assert "duplicate" in audit.context.get("reason", "")


@pytest.mark.asyncio
async def test_rep_cannot_revert_hard_win_but_can_revert_own_provisional(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    w = seeded_world
    hard = await _hard_win(session, actor_for, w, offering_a, manager_a1)
    with pytest.raises(PermissionDenied):
        await OpportunityService(session, actor_for(w.user_rep_a1)).revert_won(
            hard.id, reason="oops"
        )

    prov = await _open_opp(session, actor_for, w, offering_a)
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    await rep_svc.close_won(prov.id, provisional=True)
    reverted = await rep_svc.revert_won(prov.id, reason="customer walked back the verbal")
    assert reverted.close_outcome is None


@pytest.mark.asyncio
async def test_contract_backed_win_is_irrevertible_from_staffmind(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    w = seeded_world
    opp = await _hard_win(session, actor_for, w, offering_a, manager_a1)
    opp.contract_id = "CLM-CTR-001"
    opp.contract_status = "executed"
    await session.flush()
    with pytest.raises(Conflict, match="contract"):
        await OpportunityService(session, actor_for(manager_a1)).revert_won(
            opp.id, reason="trying anyway"
        )


@pytest.mark.asyncio
async def test_win_with_recorded_actuals_is_blocked(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    from src.services.base import ActorContext
    from src.services.revenue_actuals_service import RevenueActualsService

    w = seeded_world
    opp = await _hard_win(session, actor_for, w, offering_a, manager_a1)
    admin = ActorContext(
        org_id=w.org_a.id, user_id=w.user_exec_a.id, role="org_admin",
        region_id=w.user_exec_a.region_id, is_restricted_partner=False,
    )
    await RevenueActualsService(session, admin).record_manual(
        opportunity_id=opp.id, amount=Decimal("25000"), currency="USD",
        recognized_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    with pytest.raises(Conflict, match="actual"):
        await OpportunityService(session, actor_for(manager_a1)).revert_won(
            opp.id, reason="too late"
        )


@pytest.mark.asyncio
async def test_account_stays_active_when_another_won_deal_exists(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    w = seeded_world
    keeper = await _hard_win(session, actor_for, w, offering_a, manager_a1)
    mistake = await _hard_win(session, actor_for, w, offering_a, manager_a1)

    await OpportunityService(session, actor_for(manager_a1)).revert_won(
        mistake.id, reason="double-entered"
    )
    await session.refresh(w.account_a1)
    # The keeper win still justifies ACTIVE_CUSTOMER.
    assert w.account_a1.account_status == AccountStatus.ACTIVE_CUSTOMER
    assert keeper.close_outcome == CloseOutcome.WON


@pytest.mark.asyncio
async def test_revert_requires_reason_and_a_won_deal(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    w = seeded_world
    opp = await _open_opp(session, actor_for, w, offering_a)
    svc = OpportunityService(session, actor_for(manager_a1))
    with pytest.raises(Conflict):
        await svc.revert_won(opp.id, reason="not won yet")
    won = await _hard_win(session, actor_for, w, offering_a, manager_a1)
    with pytest.raises(Validation):
        await svc.revert_won(won.id, reason="   ")
