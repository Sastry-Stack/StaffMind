
from __future__ import annotations

import uuid

import pytest

from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.agent_decision_service import AgentDecisionService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_approving_enrichment_applies_it_through_the_engine(
    session, seeded_world, actor_for
):
    from src.models.action_intent import ActionIntent, IntentStatus

    w = seeded_world
    account = w.account_a1
    assert account.industry_type_id is None

    decision = AgentDecision(
        org_id=w.org_a.id,
        agent_id="AGT-01",
        agent_version="v1",
        linked_entity_type="accounts",
        linked_entity_id=account.id,
        triggered_by="test",
        input_summary="enrich account",
        output={
            "industry": "Healthcare",
            "revenue_band": None,
            "_meta": {"account_id": str(account.id)},
        },
        confidence=0.5,
        rationale="enrichment run",
        latency_ms=1,
        llm_provider="mock",
        hitl_status=HitlStatus.PENDING,
    )
    session.add(decision)
    await session.flush()

    exec_actor = actor_for(w.user_exec_a)
    await AgentDecisionService(session, exec_actor).approve(decision.id)

    await session.refresh(account)
    from src.services.industry_type_resolver import industry_name
    assert await industry_name(session, account.industry_type_id) == "Healthcare"

    intent = (
        await session.execute(
            ActionIntent.__table__.select().where(
                ActionIntent.intent_type == "apply_enrichment",
                ActionIntent.org_id == w.org_a.id,
            )
        )
    ).first()
    assert intent is not None
    assert intent.status == IntentStatus.EXECUTED


@pytest.mark.asyncio
async def test_rejecting_enrichment_applies_nothing(
    session, seeded_world, actor_for
):
    w = seeded_world
    account = w.account_a2
    decision = AgentDecision(
        org_id=w.org_a.id,
        agent_id="AGT-01",
        agent_version="v1",
        linked_entity_type="accounts",
        linked_entity_id=account.id,
        triggered_by="test",
        input_summary="enrich account",
        output={"industry": "Aerospace", "_meta": {"account_id": str(account.id)}},
        confidence=0.5,
        rationale="enrichment run",
        latency_ms=1,
        llm_provider="mock",
        hitl_status=HitlStatus.PENDING,
    )
    session.add(decision)
    await session.flush()

    exec_actor = actor_for(w.user_exec_a)
    await AgentDecisionService(session, exec_actor).reject(
        decision.id, reason="wrong company"
    )
    await session.refresh(account)
    from src.services.industry_type_resolver import industry_name
    assert await industry_name(session, account.industry_type_id) != "Aerospace"
    assert uuid
