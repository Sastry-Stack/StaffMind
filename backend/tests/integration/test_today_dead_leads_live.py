
from __future__ import annotations

import uuid

import pytest

from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource
from src.services.lead_service import LeadService
from src.services.today_service import TodayService

pytestmark = pytest.mark.integration


async def _seed_channel(session, org_id):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=org_id, code=channel, label="Inbound"))
    await session.flush()
    return channel


async def _lead(session, actor, w, channel, subject):
    return await LeadService(session, actor).create(
        subject=subject,
        source_channel=channel,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )


def _lead_ids(queue, kind):
    cards = list(queue["primary"]) + list(queue["more"])
    return {
        c["fingerprint"].split(":", 1)[1]
        for c in cards
        if c["type"] == kind and ":" in c["fingerprint"]
    }


@pytest.mark.asyncio
async def test_a_disqualified_lead_leaves_the_conversion_queue(
    session, seeded_world, actor_for,
):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    actor = actor_for(w.user_exec_a)
    svc = LeadService(session, actor)

    alive = await _lead(session, actor, w, ch, f"Alive {uuid.uuid4().hex[:6]}")
    dead = await _lead(session, actor, w, ch, f"Dead {uuid.uuid4().hex[:6]}")

    for ld in (alive, dead):
        await svc.mql_approve(ld.id, score=80)
        await svc.sql_approve(ld.id, rationale="test fixture", bant_override=True)

    await svc.mql_reject(dead.id, reason="not a fit after all")
    await session.flush()

    await session.refresh(dead)
    assert dead.sql_status.value == "approved", "the approval must remain history"
    assert dead.status.value == "disqualified"
    assert dead.is_deleted is False, "disqualified is NOT deleted — that is the point"

    items = await TodayService(session, actor).queue()
    ids = _lead_ids(items, "lead_conversion")

    assert str(dead.id) not in ids, "a dead lead is still being queued"
    assert str(alive.id) in ids, (
        "the fix emptied the queue instead of filtering it"
    )


@pytest.mark.asyncio
async def test_a_disqualified_lead_leaves_the_mql_review_queue(
    session, seeded_world, actor_for,
):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    actor = actor_for(w.user_exec_a)
    svc = LeadService(session, actor)

    alive = await _lead(session, actor, w, ch, f"MQL alive {uuid.uuid4().hex[:6]}")
    dead = await _lead(session, actor, w, ch, f"MQL dead {uuid.uuid4().hex[:6]}")

    await svc.sql_reject(dead.id, reason="disqualified before marketing looked")
    await session.flush()
    await session.refresh(dead)
    assert dead.mql_status.value == "pending"
    assert dead.status.value == "disqualified"

    items = await TodayService(session, actor).queue()
    ids = _lead_ids(items, "mql_review")

    assert str(dead.id) not in ids
    assert str(alive.id) in ids


@pytest.mark.asyncio
async def test_a_disqualified_lead_leaves_the_sql_review_queue(
    session, seeded_world, actor_for,
):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    actor = actor_for(w.user_exec_a)
    svc = LeadService(session, actor)

    alive = await _lead(session, actor, w, ch, f"SQL alive {uuid.uuid4().hex[:6]}")
    dead = await _lead(session, actor, w, ch, f"SQL dead {uuid.uuid4().hex[:6]}")

    for ld in (alive, dead):
        await svc.mql_approve(ld.id, score=75)
    await svc.mql_reject(dead.id, reason="withdrawn")
    await session.flush()
    await session.refresh(dead)
    assert dead.sql_status.value == "pending"
    assert dead.status.value == "disqualified"

    items = await TodayService(session, actor).queue()
    ids = _lead_ids(items, "sql_review")

    assert str(dead.id) not in ids
    assert str(alive.id) in ids


@pytest.mark.asyncio
async def test_a_converted_lead_also_leaves_the_queues(
    session, seeded_world, actor_for,
):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    actor = actor_for(w.user_exec_a)
    svc = LeadService(session, actor)

    lead = await _lead(session, actor, w, ch, f"Convert me {uuid.uuid4().hex[:6]}")
    await svc.mql_approve(lead.id, score=90)
    await session.flush()

    from src.models.lead import LeadStatus

    lead.status = LeadStatus.CONVERTED
    await session.flush()

    items = await TodayService(session, actor).queue()
    assert str(lead.id) not in _lead_ids(items, "sql_review")
