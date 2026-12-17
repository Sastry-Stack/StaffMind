
from __future__ import annotations

import pytest

from src.core.exceptions import NotFound, PermissionDenied
from src.models.opportunity import OppHeat
from src.services.account_service import AccountService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_region_scoped_role_sees_only_own_region(session, seeded_world, actor_for):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_pre_sales_a1))
    items, total = await svc.list()
    ids = {a.id for a in items}
    assert w.account_a1.id in ids
    assert w.account_a2.id not in ids, (
        "Region scoping leaked: pre_sales in A1 saw account_a2 (A2)."
    )
    assert w.account_b1.id not in ids


@pytest.mark.asyncio
async def test_sales_rep_now_sees_every_region_in_the_org(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    items, _ = await svc.list()
    ids = {a.id for a in items}
    assert w.account_a1.id in ids
    assert w.account_a2.id in ids, "amendment not in effect: rep still region-locked"
    assert w.account_b1.id not in ids, "ORG isolation must never relax"


@pytest.mark.asyncio
async def test_cross_region_get_returns_404(session, seeded_world, actor_for):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_pre_sales_a1))
    with pytest.raises(NotFound):
        await svc.get(w.account_a2.id)


@pytest.mark.asyncio
async def test_cross_tenant_get_returns_404(session, seeded_world, actor_for):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    with pytest.raises(NotFound):
        await svc.get(w.account_b1.id)


@pytest.mark.asyncio
async def test_exec_sees_all_regions_in_own_org(session, seeded_world, actor_for):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_exec_a))
    items, _ = await svc.list()
    ids = {a.id for a in items}
    assert w.account_a1.id in ids
    assert w.account_a2.id in ids
    assert w.account_b1.id not in ids


@pytest.mark.asyncio
async def test_restricted_partner_sees_only_allowlist(session, seeded_world, actor_for):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rp))
    items, total = await svc.list()
    ids = {a.id for a in items}
    assert w.account_a1.id in ids
    assert w.account_a2.id not in ids
    assert w.account_b1.id not in ids
    assert total == 1


@pytest.mark.asyncio
async def test_restricted_partner_empty_allowlist_sees_nothing(
    session, seeded_world, actor_for
):
    w = seeded_world

    rp_row = w.rp
    rp_row.allowed_account_ids = []
    await session.flush()

    svc = AccountService(session, actor_for(w.user_rp))
    items, total = await svc.list()
    assert total == 0
    assert items == []


@pytest.mark.asyncio
async def test_restricted_partner_get_outside_allowlist_returns_404(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rp))
    with pytest.raises(NotFound):
        await svc.get(w.account_a2.id)


@pytest.mark.asyncio
async def test_restricted_partner_cannot_create_account(
    session, seeded_world, actor_for
):
    from src.schemas.account import AccountCreate
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rp))
    payload = AccountCreate(name="Sneaky Inc", region_id=w.region_a1.id)
    with pytest.raises(PermissionDenied):
        await svc.create(payload)


@pytest.mark.asyncio
async def test_sales_rep_can_now_create_an_account_in_another_region(
    session, seeded_world, actor_for
):
    from src.schemas.account import AccountCreate
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    created = await svc.create(AccountCreate(name="Cross Inc", region_id=w.region_a2.id))
    assert created.region_id == w.region_a2.id
    assert (await svc.get(created.id)).id == created.id


@pytest.mark.asyncio
async def test_lead_scope_isolates_across_region(session, seeded_world, actor_for):
    from src.models.lead import SourceChannel
    from src.models.lead_source import LeadSource
    w = seeded_world
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    exec_svc = LeadService(session, actor_for(w.user_exec_a))
    lead_a1 = await exec_svc.create(
        subject="A1 Lead", source_channel=channel,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
    )
    lead_a2 = await exec_svc.create(
        subject="A2 Lead", source_channel=channel,
        region_id=w.region_a2.id, account_id=w.account_a2.id,
    )

    scoped_svc = LeadService(session, actor_for(w.user_pre_sales_a1))
    items, total = await scoped_svc.list()
    ids = {x.id for x in items}
    assert lead_a1.id in ids
    assert lead_a2.id not in ids


@pytest.mark.asyncio
async def test_opportunity_scope_isolates_across_region(
    session, seeded_world, actor_for
):
    from src.models.service_offering import ServiceOffering
    w = seeded_world
    so = ServiceOffering(org_id=w.org_a.id, name="Integration", code="INT")
    session.add(so)
    await session.flush()

    exec_svc = OpportunityService(session, actor_for(w.user_exec_a))
    opp_a1 = await exec_svc.create(
        name="A1 Deal", account_id=w.account_a1.id,
        service_offering_id=so.id, region_id=w.region_a1.id,
        tcv_currency="USD", heat=OppHeat.WARM,
    )
    opp_a2 = await exec_svc.create(
        name="A2 Deal", account_id=w.account_a2.id,
        service_offering_id=so.id, region_id=w.region_a2.id,
        tcv_currency="USD", heat=OppHeat.WARM,
    )

    scoped_svc = OpportunityService(session, actor_for(w.user_pre_sales_a1))
    items, _ = await scoped_svc.list()
    ids = {o.id for o in items}
    assert opp_a1.id in ids
    assert opp_a2.id not in ids

    rep_items, _ = await OpportunityService(
        session, actor_for(w.user_rep_a1)).list()
    rep_ids = {o.id for o in rep_items}
    assert {opp_a1.id, opp_a2.id} <= rep_ids

    rp_svc = OpportunityService(session, actor_for(w.user_rp))
    rp_items, _ = await rp_svc.list()
    rp_ids = {o.id for o in rp_items}
    assert opp_a1.id in rp_ids
    assert opp_a2.id not in rp_ids
