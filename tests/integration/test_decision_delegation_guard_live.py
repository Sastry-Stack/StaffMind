"""Live-Postgres integration test — one item, ONE decision surface.

A Scribe follow-up draft appears in two places today: as an `AgentDecision`
(provenance: "the agent wrote this") and as an `ApprovalRequest` wrapping the
engine intent (the ACTION: "send it?"). Approving the AgentDecision only ever
flipped a status flag — it never sent the email — while toasting "approved".
That is rubber-stamp theater and, worse, it makes a reviewer believe a
customer email went out when it did not.

Law: a decision whose work is delegated to the Action Execution Engine may
NOT be decided from the decision surface. It must be decided through its
approval request, where approval actually executes.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict
from src.models.action_intent import IntentStatus
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.action_engine import ActionEngine
from src.services.agent_decision_service import AgentDecisionService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id,
        name="Delegation",
        code=f"DEL-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return await OpportunityService(
        session, actor_for(seeded_world.user_rep_a1)
    ).create(
        name=f"Delegation-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=off.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("40000"),
    )


@pytest.fixture
async def contact_a1(session, seeded_world):
    from src.models.contact import Contact

    c = Contact(
        org_id=seeded_world.org_a.id,
        account_id=seeded_world.account_a1.id,
        first_name="Dana",
        last_name="Reed",
        email=f"dana-{uuid.uuid4().hex[:6]}@techcorp.test",
    )
    session.add(c)
    await session.flush()
    return c


async def _delegated_decision(session, actor, *, opp, contact, owner):
    """A Scribe-style draft: an AgentDecision PLUS the engine intent that
    carries the real send — exactly what the pipeline produces."""
    decision = AgentDecision(
        org_id=opp.org_id,
        agent_id="scribe.draft_follow_up",
        agent_version="1.0",
        triggered_by="transcript_pipeline",
        input_summary="draft",
        output={"subject": "S", "body_markdown": "B"},
        confidence=0.5,
        rationale="drafted",
        latency_ms=1,
        llm_provider="mock",
        llm_cost_usd=Decimal("0"),
        hitl_status=HitlStatus.PENDING,
        linked_entity_type="opportunities",
        linked_entity_id=opp.id,
    )
    session.add(decision)
    await session.flush()
    intent = await ActionEngine(session, actor).submit(
        intent_type="send_follow_up_email",
        subject_type="opportunities",
        subject_id=opp.id,
        payload={
            "opportunity_id": str(opp.id),
            "to_contact_id": str(contact.id),
            "subject": "S",
            "body_markdown": "B",
            "citations": [],
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="drafted",
        agent_decision_id=decision.id,
        on_behalf_of_user_id=owner.id,
    )
    return decision, intent


@pytest.mark.asyncio
async def test_engine_delegated_decision_cannot_be_approved_from_the_decision_surface(
    session, seeded_world, actor_for, opp_a1, contact_a1
):
    w = seeded_world
    owner = w.user_rep_a1
    decision, intent = await _delegated_decision(
        session, actor_for(owner), opp=opp_a1, contact=contact_a1, owner=owner
    )
    assert intent.status == IntentStatus.PENDING_APPROVAL

    svc = AgentDecisionService(session, actor_for(owner))
    with pytest.raises(Conflict) as err:
        await svc.approve(decision.id)
    assert "approval" in str(err.value).lower()

    # And the decision is untouched — no phantom "approved" state.
    fresh = (
        await session.execute(
            select(AgentDecision).where(AgentDecision.id == decision.id)
        )
    ).scalar_one()
    assert fresh.hitl_status == HitlStatus.PENDING


@pytest.mark.asyncio
async def test_non_delegated_decision_still_approves_normally(
    session, seeded_world, actor_for, opp_a1
):
    """The guard must be surgical — an ordinary advisory decision (no engine
    intent behind it) is still a normal accept/override surface."""
    w = seeded_world
    decision = AgentDecision(
        org_id=w.org_a.id,
        agent_id="AGT-03",
        agent_version="1.0",
        triggered_by="api",
        input_summary="score",
        output={"score": 80},
        confidence=0.6,
        rationale="scored",
        latency_ms=1,
        llm_provider="mock",
        llm_cost_usd=Decimal("0"),
        hitl_status=HitlStatus.PENDING,
        linked_entity_type="opportunities",
        linked_entity_id=opp_a1.id,
    )
    session.add(decision)
    await session.flush()
    out = await AgentDecisionService(session, actor_for(w.user_rep_a1)).approve(
        decision.id
    )
    assert out.hitl_status == HitlStatus.APPROVED
