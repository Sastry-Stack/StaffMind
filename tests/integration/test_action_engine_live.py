"""Live-Postgres integration tests — MISSION-002 Action Execution Engine.

The F-01 tombstone at the system level: approving an engine intent EXECUTES
real work, with the full chain (intent ↔ approval ↔ audit ↔ decision) linked
and idempotent.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict
from src.models.action_intent import IntentStatus
from src.models.activity_transcript import ActionItem
from src.services.action_engine import ActionEngine
from src.services.approval_request_service import ApprovalRequestService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id,
        name="Engine",
        code=f"ENG-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for, offering_a):
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    return await svc.create(
        name=f"Engine-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("50000"),
    )


@pytest.mark.asyncio
async def test_agent_task_intent_routes_to_approval_and_executes_on_approve(
    session, seeded_world, actor_for, opp_a1
):
    """The full F-01 kill: agent proposes → human approves → work EXISTS."""
    rep = seeded_world.user_rep_a1
    engine = ActionEngine(session, actor_for(rep))
    intent = await engine.submit(
        intent_type="create_task",
        subject_type="opportunities",
        subject_id=opp_a1.id,
        payload={
            "entity_type": "opportunities",
            "entity_id": str(opp_a1.id),
            "title": "Send the security questionnaire",
            "owner_user_id": str(rep.id),
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="extracted from meeting",
    )
    assert intent.status == IntentStatus.PENDING_APPROVAL
    assert intent.approval_request_id is not None
    # No task exists yet — recommendation ≠ mutation.
    count_before = (
        (
            await session.execute(
                select(ActionItem).where(ActionItem.opportunity_id == opp_a1.id)
            )
        )
        .scalars()
        .all()
    )
    assert count_before == []

    # Human approves → engine executes.
    approver = actor_for(rep)
    await ApprovalRequestService(session, approver).approve(intent.approval_request_id)
    executed = await ActionEngine(session, approver).execute_approved(intent.id)
    assert executed.status == IntentStatus.EXECUTED
    tasks = (
        (
            await session.execute(
                select(ActionItem).where(ActionItem.opportunity_id == opp_a1.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(tasks) == 1
    assert tasks[0].description == "Send the security questionnaire"
    # Approval marked executed — mark_executed finally has a caller.
    req = await ApprovalRequestService(session, approver).get(intent.approval_request_id)
    assert req.executed_at is not None
    # Idempotent re-execution is a no-op, not a duplicate task.
    again = await ActionEngine(session, approver).execute_approved(intent.id)
    assert again.status == IntentStatus.EXECUTED
    tasks2 = (
        (
            await session.execute(
                select(ActionItem).where(ActionItem.opportunity_id == opp_a1.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(tasks2) == 1


@pytest.mark.asyncio
async def test_idempotent_resubmit_returns_same_intent(
    session, seeded_world, actor_for, opp_a1
):
    rep = seeded_world.user_rep_a1
    engine = ActionEngine(session, actor_for(rep))
    trigger = f"test:{uuid.uuid4()}"
    payload = {
        "entity_type": "opportunities",
        "entity_id": str(opp_a1.id),
        "title": "Same work twice",
    }
    a = await engine.submit(
        intent_type="create_task",
        subject_type="opportunities",
        subject_id=opp_a1.id,
        payload=payload,
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=trigger,
        rationale="r",
    )
    b = await engine.submit(
        intent_type="create_task",
        subject_type="opportunities",
        subject_id=opp_a1.id,
        payload=payload,
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=trigger,
        rationale="r",
    )
    assert a.id == b.id


@pytest.mark.asyncio
async def test_idempotency_enforced_at_the_database(
    session, seeded_world, actor_for, opp_a1
):
    """PP-C2 — the unique index is the real guarantee: even if two inserts
    slip past the application check (a concurrency race), the DB rejects the
    duplicate (org_id, idempotency_key)."""
    from sqlalchemy.exc import IntegrityError

    from src.models.action_intent import ActionIntent

    rep = seeded_world.user_rep_a1
    engine = ActionEngine(session, actor_for(rep))
    first = await engine.submit(
        intent_type="create_task", subject_type="opportunities",
        subject_id=opp_a1.id,
        payload={"entity_type": "opportunities", "entity_id": str(opp_a1.id),
                 "title": "Race"},
        actor_kind="agent", actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}", rationale="r",
    )
    # A second row with the SAME (org_id, idempotency_key) must be rejected.
    dup = ActionIntent(
        org_id=seeded_world.org_a.id, intent_type="create_task",
        actor_kind="agent", actor_agent_id="scribe",
        on_behalf_of_user_id=rep.id, subject_type="opportunities",
        subject_id=opp_a1.id, payload={}, evidence_refs=[],
        status=IntentStatus.PENDING_APPROVAL,
        idempotency_key=first.idempotency_key, correlation_id=uuid.uuid4(),
    )
    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            session.add(dup)
            await session.flush()


@pytest.mark.asyncio
async def test_pre_approved_task_executes_immediately(
    session, seeded_world, actor_for, opp_a1
):
    """The AGT-06 pattern: the human tag decision carries the authority."""
    rep = seeded_world.user_rep_a1
    engine = ActionEngine(session, actor_for(rep))
    intent = await engine.submit(
        intent_type="create_task",
        subject_type="opportunities",
        subject_id=opp_a1.id,
        payload={
            "entity_type": "opportunities",
            "entity_id": str(opp_a1.id),
            "title": "Pre-approved by tag review",
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="tag approved",
        pre_approved_by=rep.id,
    )
    assert intent.status == IntentStatus.EXECUTED
    assert intent.approval_request_id is None


@pytest.mark.asyncio
async def test_customer_visible_send_cannot_be_executed_by_unrelated_rep(
    session, seeded_world, actor_for, opp_a1
):
    """L1 floor + owner guard: a peer rep cannot release someone else's
    customer email even if the role gate would let them approve."""
    rep1 = seeded_world.user_rep_a1
    contact_id = opp_a1.primary_contact_id
    if contact_id is None:
        pytest.skip("world has no primary contact; guard covered by unit tests")
    engine = ActionEngine(session, actor_for(rep1))
    intent = await engine.submit(
        intent_type="send_follow_up_email",
        subject_type="opportunities",
        subject_id=opp_a1.id,
        payload={
            "opportunity_id": str(opp_a1.id),
            "to_contact_id": str(contact_id),
            "subject": "Follow-up",
            "body_markdown": "Thanks for the meeting.",
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="draft",
    )
    assert intent.status == IntentStatus.PENDING_APPROVAL
    other_rep = actor_for(seeded_world.user_rep_a2)
    with pytest.raises(Conflict, match="owner or a sales manager"):
        await ActionEngine(session, other_rep).execute_approved(intent.id)


@pytest.mark.asyncio
async def test_rejected_intent_never_executes(session, seeded_world, actor_for, opp_a1):
    rep = seeded_world.user_rep_a1
    engine = ActionEngine(session, actor_for(rep))
    intent = await engine.submit(
        intent_type="create_task",
        subject_type="opportunities",
        subject_id=opp_a1.id,
        payload={
            "entity_type": "opportunities",
            "entity_id": str(opp_a1.id),
            "title": "Should never exist",
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="r",
    )
    await engine.reject(intent.id, reason="not relevant")
    assert intent.status == IntentStatus.REJECTED
    with pytest.raises(Conflict):
        await engine.execute_approved(intent.id)
    tasks = (
        (
            await session.execute(
                select(ActionItem).where(
                    ActionItem.opportunity_id == opp_a1.id,
                    ActionItem.description == "Should never exist",
                )
            )
        )
        .scalars()
        .all()
    )
    assert tasks == []
