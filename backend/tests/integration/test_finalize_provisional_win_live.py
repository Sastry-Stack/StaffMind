
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied, Validation
from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id,
        name="Integration",
        code=f"INT-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager_a1(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr",
        last_name="A1",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _provisional_won_opp(session, seeded_world, actor_for, offering):
    rep = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    opp = await rep.create(
        name=f"Finalize {uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("250000"),
    )
    await rep.close_won(opp.id, provisional=True)
    return opp


@pytest.mark.asyncio
async def test_manager_finalizes_provisional_win_with_evidence(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    opp = await _provisional_won_opp(session, seeded_world, actor_for, offering_a)
    mgr = OpportunityService(session, actor_for(manager_a1))
    won = await mgr.close_won(
        opp.id,
        provisional=False,
        won_exception_reason="customer_paper",
        evidence_ref="signed PO #4471",
    )
    assert won.close_outcome == CloseOutcome.WON


@pytest.mark.asyncio
async def test_rep_cannot_finalize_a_provisional_win(
    session, seeded_world, actor_for, offering_a
):
    opp = await _provisional_won_opp(session, seeded_world, actor_for, offering_a)
    rep = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep.close_won(opp.id, provisional=False,
                            won_exception_reason="customer_paper",
                            evidence_ref="x")


@pytest.mark.asyncio
async def test_finalize_without_evidence_is_blocked(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    opp = await _provisional_won_opp(session, seeded_world, actor_for, offering_a)
    mgr = OpportunityService(session, actor_for(manager_a1))
    with pytest.raises(Validation):
        await mgr.close_won(opp.id, provisional=False)
