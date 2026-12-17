
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.agent_decision_service import AgentDecisionService

pytestmark = pytest.mark.integration


async def _decision(
    session, *, org_id, entity_id, status, agent_id="AGT-01", minutes_ago=0
):
    d = AgentDecision(
        org_id=org_id,
        agent_id=agent_id,
        agent_version="1.0",
        triggered_by="org_admin",
        input_summary="research",
        output={"industry": "Manufacturing"},
        confidence=0.5,
        rationale="researched",
        latency_ms=1,
        llm_provider="mock",
        llm_cost_usd=Decimal("0"),
        hitl_status=status,
        linked_entity_type="accounts",
        linked_entity_id=entity_id,
    )
    if minutes_ago:
        d.created_at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    session.add(d)
    await session.flush()
    return d


@pytest.mark.asyncio
async def test_history_returns_every_run_newest_first_including_declined(
    session, seeded_world, actor_for
):
    w = seeded_world
    acct = w.account_a1
    first = await _decision(
        session, org_id=w.org_a.id, entity_id=acct.id,
        status=HitlStatus.APPROVED, minutes_ago=30,
    )
    second = await _decision(
        session, org_id=w.org_a.id, entity_id=acct.id,
        status=HitlStatus.REJECTED, minutes_ago=20,
    )
    third = await _decision(
        session, org_id=w.org_a.id, entity_id=acct.id,
        status=HitlStatus.PENDING, minutes_ago=10,
    )

    svc = AgentDecisionService(session, actor_for(w.user_exec_a))
    rows = await svc.history_for_entity(
        agent_id="AGT-01", entity_type="accounts", entity_id=acct.id
    )

    ids = [r.id for r in rows]
    assert {first.id, second.id, third.id} <= set(ids)
    assert ids.index(third.id) < ids.index(second.id) < ids.index(first.id)
    assert HitlStatus.REJECTED in {r.hitl_status for r in rows}


@pytest.mark.asyncio
async def test_history_is_scoped_to_the_agent_and_the_entity(
    session, seeded_world, actor_for
):
    w = seeded_world
    mine = await _decision(
        session, org_id=w.org_a.id, entity_id=w.account_a1.id,
        status=HitlStatus.APPROVED,
    )
    other_entity = await _decision(
        session, org_id=w.org_a.id, entity_id=uuid.uuid4(),
        status=HitlStatus.APPROVED,
    )
    other_agent = await _decision(
        session, org_id=w.org_a.id, entity_id=w.account_a1.id,
        status=HitlStatus.APPROVED, agent_id="AGT-99",
    )

    svc = AgentDecisionService(session, actor_for(w.user_exec_a))
    ids = {
        r.id
        for r in await svc.history_for_entity(
            agent_id="AGT-01", entity_type="accounts", entity_id=w.account_a1.id
        )
    }
    assert mine.id in ids
    assert other_entity.id not in ids
    assert other_agent.id not in ids


@pytest.mark.asyncio
async def test_history_never_crosses_the_org_boundary(
    session, seeded_world, actor_for
):
    w = seeded_world
    shared_id = w.account_a1.id
    theirs = await _decision(
        session, org_id=w.org_b.id, entity_id=shared_id, status=HitlStatus.APPROVED
    )
    mine = await _decision(
        session, org_id=w.org_a.id, entity_id=shared_id, status=HitlStatus.APPROVED
    )

    svc = AgentDecisionService(session, actor_for(w.user_exec_a))
    ids = {
        r.id
        for r in await svc.history_for_entity(
            agent_id="AGT-01", entity_type="accounts", entity_id=shared_id
        )
    }
    assert mine.id in ids
    assert theirs.id not in ids


@pytest.mark.asyncio
async def test_limit_is_bounded_so_a_side_panel_cannot_pull_the_table(
    session, seeded_world, actor_for
):
    w = seeded_world
    for _ in range(4):
        await _decision(
            session, org_id=w.org_a.id, entity_id=w.account_a1.id,
            status=HitlStatus.APPROVED,
        )
    svc = AgentDecisionService(session, actor_for(w.user_exec_a))

    assert len(
        await svc.history_for_entity(
            agent_id="AGT-01", entity_type="accounts",
            entity_id=w.account_a1.id, limit=2,
        )
    ) == 2
    assert len(
        await svc.history_for_entity(
            agent_id="AGT-01", entity_type="accounts",
            entity_id=w.account_a1.id, limit=0,
        )
    ) == 1
    assert len(
        await svc.history_for_entity(
            agent_id="AGT-01", entity_type="accounts",
            entity_id=w.account_a1.id, limit=10_000,
        )
    ) <= 50


@pytest.mark.asyncio
async def test_equal_timestamps_still_return_a_stable_order(
    session, seeded_world, actor_for
):
    w = seeded_world
    for _ in range(5):
        await _decision(
            session, org_id=w.org_a.id, entity_id=w.account_a1.id,
            status=HitlStatus.APPROVED,
        )
    svc = AgentDecisionService(session, actor_for(w.user_exec_a))
    kwargs = dict(agent_id="AGT-01", entity_type="accounts", entity_id=w.account_a1.id)

    once = [r.id for r in await svc.history_for_entity(**kwargs)]
    twice = [r.id for r in await svc.history_for_entity(**kwargs)]
    assert once == twice
    latest = await svc.latest_for_entity(**kwargs)
    assert latest is not None
    assert latest.id == once[0]
