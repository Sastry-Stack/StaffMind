"""Live-Postgres integration test — the run history of one agent on one entity.

`latest_for_entity` answers "what does the agent say now". It cannot answer
"has anyone researched this before, and did we accept it?" — a re-enrich
overwrites the visible result, so a run a colleague reviewed and DECLINED left
no trace on the panel at all, and the next reader re-ran it and re-decided from
scratch.

`history_for_entity` is that trail. What these tests hold:
  - newest first, and DECLINED runs are in it (they are the whole point)
  - scoped to the (agent, entity) pair — another account's runs never leak in
  - Iron Rule 4: another ORG's runs never leak in, even for the same agent
  - the limit is bounded, so a side-panel disclosure cannot pull a whole table
"""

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
    # `created_at` defaults to now(), which Postgres evaluates at TRANSACTION
    # start — so rows created inside one test share a timestamp to the
    # microsecond and there is nothing to order by. Stamp it explicitly: this
    # test is about ordering, so the timestamps have to be the real input.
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
    # All three present — a declined run is the one the panel could not show.
    assert {first.id, second.id, third.id} <= set(ids)
    # Newest first: the reader is asking "what happened most recently".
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
    # Same agent, DIFFERENT account.
    other_entity = await _decision(
        session, org_id=w.org_a.id, entity_id=uuid.uuid4(),
        status=HitlStatus.APPROVED,
    )
    # Same account, DIFFERENT agent.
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
    """Iron Rule 4. The entity id is the ONLY thing shared here — a run
    recorded under another org against the same id must not be readable."""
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
    # Absurd inputs are clamped into range, not rejected and not honoured.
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
    """Two runs recorded in the same transaction share `created_at` exactly
    (Postgres now() is transaction-start time). Without a tie-break the list
    came back in arbitrary physical row order and could reshuffle between
    reads, which reads as data changing on its own."""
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
    # And the panel's own "latest" agrees with the top of its history, rather
    # than showing one run while the history leads with another.
    latest = await svc.latest_for_entity(**kwargs)
    assert latest is not None
    assert latest.id == once[0]
