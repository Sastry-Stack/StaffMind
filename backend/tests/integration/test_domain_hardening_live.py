
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import Conflict
from src.models.account import AccountStatus
from src.models.lead import LeadStatus, SourceChannel, SqlStatus
from src.models.lead_source import LeadSource
from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService
from src.services.target_forecast_service import SowService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Hardening", code=f"HDN-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="A1",
        role=UserRole.SALES_MANAGER, region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


@pytest.mark.asyncio
async def test_sow_attach_hard_close_activates_the_account(
    session, seeded_world, actor_for, offering, manager
):
    acct = seeded_world.account_a1
    acct.account_status = AccountStatus.PROSPECT
    await session.flush()

    rep_svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    opp = await rep_svc.create(
        name=f"SOW-{uuid.uuid4().hex[:6]}",
        account_id=acct.id,
        service_offering_id=offering.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("100000"),
    )
    await rep_svc.close_won(opp.id, provisional=True)

    await SowService(session, actor_for(manager)).attach_manual(
        opportunity_id=opp.id,
        total_amount=Decimal("100000"),
        currency="USD",
        signed_at_iso=None,
        payment_terms={},
    )

    await session.refresh(opp)
    await session.refresh(acct)
    assert opp.close_outcome == CloseOutcome.WON
    assert acct.account_status == AccountStatus.ACTIVE_CUSTOMER, (
        "SOW-attach hard-close must run the same activation as close_won"
    )


@pytest.mark.asyncio
async def test_disqualified_lead_cannot_be_converted(
    session, seeded_world, actor_for, offering
):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=seeded_world.org_a.id, code=channel, label="Inbound"))
    await session.flush()

    lead = await LeadService(session, actor_for(seeded_world.user_exec_a)).create(
        subject="Edge lead", source_channel=channel,
        region_id=seeded_world.region_a1.id, account_id=seeded_world.account_a1.id,
    )
    lead.status = LeadStatus.DISQUALIFIED
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()

    opp_svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
    with pytest.raises(Conflict, match="disqualified"):
        await opp_svc.convert_lead(lead_id=lead.id)
