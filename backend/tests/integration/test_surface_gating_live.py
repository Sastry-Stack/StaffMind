
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import NotFound, PermissionDenied
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for):
    from src.models.service_offering import ServiceOffering

    w = seeded_world
    off = ServiceOffering(org_id=w.org_a.id, name="SG", code=f"SG-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Gate-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("10000"),
    )


@pytest.mark.asyncio
async def test_coach_latest_is_deal_scoped(session, seeded_world, actor_for, opp_a1):
    from src.services.deal_coach_service import DealCoachService

    with pytest.raises(NotFound):
        await DealCoachService(
            session, actor_for(seeded_world.user_pre_sales_a2)
        ).latest(opp_a1.id)


@pytest.mark.asyncio
async def test_revenue_controller_is_leadership_gated(session, seeded_world, actor_for):
    from src.services.revenue_controller_service import RevenueControllerService

    rep_svc = RevenueControllerService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep_svc.latest_review()
    with pytest.raises(PermissionDenied):
        await rep_svc.movement()
    rp_svc = RevenueControllerService(session, actor_for(seeded_world.user_rp))
    with pytest.raises(PermissionDenied):
        await rp_svc.latest_review()


@pytest.mark.asyncio
async def test_digest_send_now_override_address_is_manager_plus(
    session, seeded_world, actor_for
):
    from src.services.digest_service import DigestService

    rep = DigestService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep.send_now(
            digest_type="sales_leader_weekly", to_email="anyone@external.test"
        )
    rp = DigestService(session, actor_for(seeded_world.user_rp))
    with pytest.raises(PermissionDenied):
        await rp.send_now(digest_type="sales_leader_weekly")
