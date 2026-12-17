
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import Validation
from src.models.contact import Contact
from src.models.service_offering import ServiceOffering
from src.schemas.account import AccountCreate, AccountUpdate
from src.services.account_service import AccountService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="FK", code=f"FK-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _contact_on(session, org_id, account_id):
    c = Contact(
        org_id=org_id, account_id=account_id, first_name="Wrong",
        last_name="Account", email=f"wa-{uuid.uuid4().hex[:6]}@x.test",
    )
    session.add(c)
    await session.flush()
    return c


@pytest.mark.asyncio
async def test_opportunity_create_rejects_contact_of_other_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    stray = await _contact_on(session, w.org_a.id, w.account_a2.id)

    with pytest.raises(Validation):
        await OpportunityService(session, actor_for(w.user_exec_a)).create(
            name="Wrong-Contact",
            account_id=w.account_a1.id,
            primary_contact_id=stray.id,
            service_offering_id=offering.id,
            region_id=w.region_a1.id,
            tcv_currency="USD",
        )


@pytest.mark.asyncio
async def test_opportunity_update_rejects_contact_of_other_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"FK-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
    )
    stray = await _contact_on(session, w.org_a.id, w.account_a2.id)
    with pytest.raises(Validation):
        await OpportunityService(session, actor_for(w.user_rep_a1)).update_details(
            opp.id, primary_contact_id=stray.id, primary_contact_id_set=True
        )

    ok = await _contact_on(session, w.org_a.id, w.account_a1.id)
    updated = await OpportunityService(session, actor_for(w.user_rep_a1)).update_details(
        opp.id, primary_contact_id=ok.id, primary_contact_id_set=True
    )
    assert updated.primary_contact_id == ok.id


@pytest.mark.asyncio
async def test_account_update_rejects_contact_of_other_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    acct = await svc.create(
        AccountCreate(name=f"FK-Acct {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id)
    )
    stray = await _contact_on(session, w.org_a.id, w.account_a1.id)
    with pytest.raises(Validation):
        await svc.update(acct.id, AccountUpdate(primary_contact_id=stray.id))


@pytest.mark.asyncio
async def test_account_create_rejects_primary_contact(session, seeded_world, actor_for):
    w = seeded_world
    stray = await _contact_on(session, w.org_a.id, w.account_a1.id)
    with pytest.raises(Validation):
        await AccountService(session, actor_for(w.user_rep_a1)).create(
            AccountCreate(
                name=f"New {uuid.uuid4().hex[:6]}",
                region_id=w.region_a1.id,
                primary_contact_id=stray.id,
            )
        )


@pytest.mark.asyncio
async def test_lead_contact_guards(session, seeded_world, actor_for):
    from src.models.lead import SourceChannel
    from src.models.lead_source import LeadSource

    w = seeded_world
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    svc = LeadService(session, actor_for(w.user_rep_a1))
    stray = await _contact_on(session, w.org_a.id, w.account_a2.id)
    ok = await _contact_on(session, w.org_a.id, w.account_a1.id)

    with pytest.raises(Validation):
        await svc.create(
            subject="Bad contact",
            source_channel=channel,
            region_id=w.region_a1.id,
            account_id=w.account_a1.id,
            primary_contact_id=stray.id,
        )

    company_less = await svc.create(
        subject="No account",
        source_channel=channel,
        region_id=w.region_a1.id,
        company_name="Fresh Co",
        primary_contact_id=ok.id,
    )
    assert company_less.account_id is None
    assert company_less.primary_contact_id == ok.id

    lead = await svc.create(
        subject="Good contact",
        source_channel=channel,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
        primary_contact_id=ok.id,
    )
    assert lead.primary_contact_id == ok.id

    with pytest.raises(Validation):
        await svc.update(lead.id, primary_contact_id=stray.id)
