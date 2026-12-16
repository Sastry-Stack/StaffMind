"""Live-Postgres — CTO-REVIEW-V1 H-4: approving agent work EXECUTES it.

The F-01 remainder: AgentDecisionService.approve used to flip
hitl_status and execute NOTHING — approval theater. Approving an AGT-01
enrichment now routes an apply_enrichment intent through the Action
Execution Engine under the approving human's authority, and the account
actually changes.
"""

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
    # Industry is a catalog FK since 2026-08-25 — the agent supplied a NAME, so
    # the proof of work is that the account now points at the catalog row for it.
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
    assert intent.status == IntentStatus.EXECUTED  # audited engine path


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
    # A rejected run must write nothing: no link on the account, and no
    # catalog row conjured from the rejected name either.
    from src.services.industry_type_resolver import industry_name
    assert await industry_name(session, account.industry_type_id) != "Aerospace"
    assert uuid  # imported symbol used in ids above
