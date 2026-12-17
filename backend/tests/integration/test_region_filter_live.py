
from __future__ import annotations

import uuid

import pytest

from src.models.contact import Contact
from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _seed_channel(session, org_id):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=org_id, code=channel, label="Inbound"))
    await session.flush()
    return channel


async def _lead(session, actor_for, w, channel, *, subject, region, account_id):
    return await LeadService(session, actor_for(w.user_exec_a)).create(
        subject=subject, source_channel=channel,
        region_id=region.id, account_id=account_id,
    )


async def _seed_two_region_leads(session, actor_for, w):
    ch = await _seed_channel(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    a1 = await _lead(session, actor_for, w, ch, subject=f"R1-{tag}",
                     region=w.region_a1, account_id=w.account_a1.id)
    a2 = await _lead(session, actor_for, w, ch, subject=f"R2-{tag}",
                     region=w.region_a2, account_id=w.account_a2.id)
    return a1, a2


@pytest.mark.asyncio
async def test_a_lead_is_returned_for_its_own_region_and_not_another(
    session, seeded_world, actor_for
):
    w = seeded_world
    a1, a2 = await _seed_two_region_leads(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))

    in_r1, _ = await svc.list(region_id=w.region_a1.id, limit=200)
    ids_r1 = {x.id for x in in_r1}
    assert a1.id in ids_r1
    assert a2.id not in ids_r1

    in_r2, _ = await svc.list(region_id=w.region_a2.id, limit=200)
    ids_r2 = {x.id for x in in_r2}
    assert a2.id in ids_r2
    assert a1.id not in ids_r2


@pytest.mark.asyncio
async def test_two_regions_return_both(session, seeded_world, actor_for):
    w = seeded_world
    a1, a2 = await _seed_two_region_leads(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))

    both, total = await svc.list(
        region_id=[w.region_a1.id, w.region_a2.id], limit=200
    )
    ids = {x.id for x in both}
    assert {a1.id, a2.id} <= ids
    assert total == len(both)


@pytest.mark.asyncio
async def test_an_unrestricted_actor_sees_both_regions_unfiltered(
    session, seeded_world, actor_for
):
    w = seeded_world
    a1, a2 = await _seed_two_region_leads(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))

    rows, _ = await svc.list(limit=200)
    assert {a1.id, a2.id} <= {x.id for x in rows}


@pytest.mark.asyncio
async def test_the_filter_never_widens_region_scope_on_leads(
    session, seeded_world, actor_for
):
    w = seeded_world
    _a1, a2 = await _seed_two_region_leads(session, actor_for, w)
    scoped = LeadService(session, actor_for(w.user_pre_sales_a1))

    rows, total = await scoped.list(region_id=w.region_a2.id, limit=200)
    assert [x.id for x in rows] == []
    assert total == 0
    unscoped, _ = await LeadService(
        session, actor_for(w.user_exec_a)
    ).list(region_id=w.region_a2.id, limit=200)
    assert a2.id in {x.id for x in unscoped}


@pytest.mark.asyncio
async def test_the_summary_agrees_with_the_filtered_list(
    session, seeded_world, actor_for
):
    w = seeded_world
    a1, _a2 = await _seed_two_region_leads(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))

    rows, _ = await svc.list(
        region_id=w.region_a1.id, include_terminal=True, limit=200
    )
    summary = await svc.summarize(
        group_by="status", include_terminal=True, region_id=w.region_a1.id
    )
    assert summary["totals"]["count"] == len(rows)
    assert a1.id in {x.id for x in rows}


async def _contact(session, w, *, account_id, last_name):
    c = Contact(
        org_id=w.org_a.id, account_id=account_id,
        first_name="Test", last_name=last_name,
        email=f"{uuid.uuid4().hex[:10]}@example.com",
        owner_user_id=w.user_rep_a1.id,
    )
    session.add(c)
    await session.flush()
    return c


@pytest.mark.asyncio
async def test_a_contact_is_filtered_by_its_accounts_region(
    session, seeded_world, actor_for
):
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    c1 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"R1{tag}")
    c2 = await _contact(session, w, account_id=w.account_a2.id, last_name=f"R2{tag}")
    svc = ContactService(session, actor_for(w.user_exec_a))

    rows, total = await svc.list(region_id=w.region_a1.id, limit=200)
    ids = {r["id"] for r in rows}
    assert c1.id in ids
    assert c2.id not in ids
    assert total == len(rows)


@pytest.mark.asyncio
async def test_two_regions_return_both_contacts(session, seeded_world, actor_for):
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    c1 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"M1{tag}")
    c2 = await _contact(session, w, account_id=w.account_a2.id, last_name=f"M2{tag}")
    svc = ContactService(session, actor_for(w.user_exec_a))

    rows, _ = await svc.list(
        region_id=[w.region_a1.id, w.region_a2.id], limit=200
    )
    assert {c1.id, c2.id} <= {r["id"] for r in rows}


@pytest.mark.asyncio
async def test_an_unparented_contact_matches_no_region_filter(
    session, seeded_world, actor_for
):
    w = seeded_world
    orphan = await _contact(
        session, w, account_id=None, last_name=f"Orphan{uuid.uuid4().hex[:8]}"
    )
    svc = ContactService(session, actor_for(w.user_exec_a))

    unfiltered, _ = await svc.list(limit=200)
    assert orphan.id in {r["id"] for r in unfiltered}

    filtered, _ = await svc.list(region_id=w.region_a1.id, limit=200)
    assert orphan.id not in {r["id"] for r in filtered}


@pytest.mark.asyncio
async def test_the_filter_never_widens_region_scope_on_contacts(
    session, seeded_world, actor_for
):
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    c2 = await _contact(session, w, account_id=w.account_a2.id, last_name=f"S{tag}")
    scoped = ContactService(session, actor_for(w.user_pre_sales_a1))

    rows, total = await scoped.list(region_id=w.region_a2.id, limit=200)
    assert [r["id"] for r in rows] == []
    assert total == 0

    unscoped, _ = await ContactService(
        session, actor_for(w.user_exec_a)
    ).list(region_id=w.region_a2.id, limit=200)
    assert c2.id in {r["id"] for r in unscoped}
