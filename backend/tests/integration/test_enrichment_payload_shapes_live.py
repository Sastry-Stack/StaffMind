
from __future__ import annotations

import pytest

from src.models.action_intent import ActionIntent, IntentStatus
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.action_engine import coerce_revenue_band
from src.services.agent_decision_service import (
    AgentDecisionService,
    _as_text,
)

pytestmark = pytest.mark.integration


def _decision(w, account, output: dict) -> AgentDecision:
    return AgentDecision(
        org_id=w.org_a.id,
        agent_id="AGT-01",
        agent_version="v1",
        linked_entity_type="accounts",
        linked_entity_id=account.id,
        triggered_by="test",
        input_summary="enrich account",
        output={**output, "_meta": {"account_id": str(account.id)}},
        confidence=0.5,
        rationale="enrichment run",
        latency_ms=1,
        llm_provider="mock",
        hitl_status=HitlStatus.PENDING,
    )


async def _approve(session, w, actor_for, output: dict):
    d = _decision(w, w.account_a1, output)
    session.add(d)
    await session.flush()
    await AgentDecisionService(session, actor_for(w.user_exec_a)).approve(d.id)
    return d


async def _intent_for(session, w, decision):
    from sqlalchemy import select
    return (
        await session.execute(
            select(ActionIntent).where(ActionIntent.agent_decision_id == decision.id)
        )
    ).scalars().first()


@pytest.mark.asyncio
async def test_a_hedged_industry_list_no_longer_kills_the_run(
    session, seeded_world, actor_for
):
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "industry": ["Manufacturing", "Mining & Metals"],
        "employee_count": 5000,
        "sources": ["https://example.com/a"],
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None, "the run must reach the engine, not 422"
    assert intent.payload["employee_count"] == 5000
    assert intent.payload["sources"] == ["https://example.com/a"]
    assert intent.payload["industry"] == "Manufacturing"


@pytest.mark.asyncio
async def test_revenue_band_as_a_number_costs_only_that_field(
    session, seeded_world, actor_for
):
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "revenue_band": 3_500_000_000,
        "industry": "Manufacturing",
        "employee_count": 1200,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None
    assert intent.payload["employee_count"] == 1200
    assert intent.payload["industry"] == "Manufacturing"


@pytest.mark.asyncio
async def test_a_long_industry_sentence_costs_only_its_own_tail(
    session, seeded_world, actor_for
):
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "industry": "x" * 2500,
        "employee_count": 800,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None
    assert len(intent.payload["industry"]) == 2000
    assert intent.payload["employee_count"] == 800


@pytest.mark.asyncio
async def test_a_structured_industry_object_is_dropped_not_guessed_at(
    session, seeded_world, actor_for
):
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "industry": {"primary": "Manufacturing", "secondary": "Mining"},
        "employee_count": 640,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None
    assert intent.payload["industry"] is None
    assert intent.payload["employee_count"] == 640


@pytest.mark.asyncio
async def test_a_well_formed_run_still_applies(session, seeded_world, actor_for):
    from src.services.industry_type_resolver import industry_name

    w = seeded_world
    account = w.account_a1
    d = await _approve(session, w, actor_for, {
        "industry": "Healthcare", "employee_count": 3200,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None
    assert intent.status in (IntentStatus.EXECUTED, IntentStatus.APPROVED)
    await session.refresh(account)
    assert await industry_name(session, account.industry_type_id) == "Healthcare"


@pytest.mark.asyncio
async def test_a_run_with_nothing_usable_still_applies_nothing(
    session, seeded_world, actor_for
):
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "industry": None, "revenue_band": {}, "employee_count": "unknown",
    })
    assert await _intent_for(session, w, d) is None


def test_as_text_never_invents_a_value():
    assert _as_text(True) is None
    assert _as_text(False) is None
    assert _as_text(None) is None
    assert _as_text({}) is None
    assert _as_text([]) is None
    assert _as_text('   ') is None
    assert _as_text(['', None, {}]) is None


def test_as_text_keeps_what_is_there():
    assert _as_text('Manufacturing') == 'Manufacturing'
    assert _as_text('  Manufacturing  ') == 'Manufacturing'
    assert _as_text(['Mining', 'Manufacturing']) == 'Mining'
    assert _as_text([None, '', 'Retail']) == 'Retail'
    assert _as_text(1200) == '1200'
    assert len(_as_text('y' * 5000)) == 2000
    assert _as_text([['Software & SaaS']]) == 'Software & SaaS'


def test_revenue_band_tolerates_spelling_but_not_invention():
    from src.models.account import RevenueBand

    assert coerce_revenue_band('over_1b') is RevenueBand.OVER_1B
    assert coerce_revenue_band('Over 1B') is RevenueBand.OVER_1B
    assert coerce_revenue_band('OVER-1B') is RevenueBand.OVER_1B
    assert coerce_revenue_band('OVER_1B') is RevenueBand.OVER_1B
    assert coerce_revenue_band('under_50m') is RevenueBand.UNDER_50M

    for junk in ('1B-5B', 'Large', '$300M', '3500000000', '', '   ', None, True, {}):
        assert coerce_revenue_band(junk) is None, junk


@pytest.mark.asyncio
async def test_an_unknown_band_is_refused_out_loud_and_costs_only_itself(
    session, seeded_world, actor_for
):
    w = seeded_world
    account = w.account_a1
    before = account.revenue_band
    d = await _approve(session, w, actor_for, {
        "revenue_band": "1B-5B",
        "industry": "Healthcare",
        "employee_count": 410,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None

    await session.refresh(account)
    assert account.revenue_band == before
    assert (intent.result or {}).get("ignored", {}).get("revenue_band") == "1B-5B"
    assert account.employee_count == 410
