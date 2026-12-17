
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from src.core.exceptions import Conflict, PermissionDenied, Validation
from src.models.opportunity import CloseOutcome, OppStage
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Demo", code=f"DM-{uuid.uuid4().hex[:6]}"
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


async def _opp(session, actor_for, w, offering, *, tcv, close_date=date(2099, 12, 31)):
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Demo-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=tcv,
        expected_close_date=close_date,
    )


@pytest.mark.asyncio
async def test_zero_value_deal_cannot_advance(session, seeded_world, actor_for, offering_a):
    w = seeded_world
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    opp = await _opp(session, actor_for, w, offering_a, tcv=Decimal("0"))

    with pytest.raises(Validation):
        await svc.change_stage(opp.id, new_stage=OppStage.DEVELOPING)

    await svc.update_details(
        opp.id, tcv_amount=Decimal("120000"), tcv_amount_set=True
    )
    moved = await svc.change_stage(opp.id, new_stage=OppStage.DEVELOPING)
    assert moved.stage == OppStage.DEVELOPING

    back = await svc.change_stage(
        opp.id, new_stage=OppStage.QUALIFYING, reason="requalifying scope"
    )
    assert back.stage == OppStage.QUALIFYING


@pytest.mark.asyncio
async def test_closed_deal_details_are_immutable_server_side(
    session, seeded_world, actor_for, offering_a
):
    w = seeded_world
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    opp = await _opp(session, actor_for, w, offering_a, tcv=Decimal("50000"))
    opp.close_outcome = CloseOutcome.WON
    await session.flush()

    with pytest.raises(Conflict):
        await svc.update_details(
            opp.id, tcv_amount=Decimal("999999"), tcv_amount_set=True
        )


@pytest.mark.asyncio
async def test_soft_delete_is_manager_plus_on_every_record(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    w = seeded_world
    opp = await _opp(session, actor_for, w, offering_a, tcv=Decimal("10000"))

    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep_svc.delete(opp.id)

    mgr_svc = OpportunityService(session, actor_for(manager_a1))
    await mgr_svc.delete(opp.id)
    restored = await mgr_svc.bulk_restore([opp.id])
    assert restored == 1

    from src.models.lead import SourceChannel
    from src.models.lead_source import LeadSource
    from src.services.lead_service import LeadService

    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    lead = await LeadService(session, actor_for(w.user_rep_a1)).create(
        subject="Mgr-delete", source_channel=channel, region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )
    with pytest.raises(PermissionDenied):
        await LeadService(session, actor_for(w.user_rep_a1)).delete(lead.id)
    await LeadService(session, actor_for(manager_a1)).delete(lead.id)

    from src.services.contact_service import ContactService

    contact = await ContactService(session, actor_for(w.user_rep_a1)).create(
        account_id=w.account_a1.id, first_name="Del", last_name="Me",
        email=f"del-{uuid.uuid4().hex[:6]}@x.test",
    )
    deleted = await ContactService(session, actor_for(manager_a1)).bulk_delete(
        [contact.id]
    )
    assert deleted == 1
