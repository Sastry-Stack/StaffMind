"""Live-Postgres integration tests — the approval-inbox UX overhaul.

Four laws land together (2026-07-26 — "the queue must be lovable"):

1. **Approve-with-edit** (005 §6 card anatomy): a reviewer may amend the
   HUMAN-TEXT fields (subject / body) of a pending customer-visible intent;
   the EDITED text is what executes; the amendment is audited with the
   previous values; non-whitelisted fields are untouchable; only someone
   with execute authority may amend.
2. **No placeholder sends**: a draft body containing "[Your Name]" is signed
   with the real sender's name at execution — a customer never receives a
   placeholder.
3. **No stale or duplicate drafts**: a newer follow-up draft for the same
   deal SUPERSEDES the older pending one (intent rejected, wrapper approval
   closed as `superseded`), and customer-visible sends carry a SHORT
   approval SLA (1 business day, not the 5-day default) so "thank you for
   your time today" can never be approved a week later.
4. **Informational agents never flood the queue**: a read-only narrator
   (AGT-07 stale-stage nudge) writes provenance, not pending HITL rows —
   even under the BETA gate — and the scan supersedes its own older
   pending nudges per opportunity.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict, Validation
from src.models.action_intent import ActionIntent, IntentStatus
from src.models.approval_request import ApprovalRequest
from src.services.action_engine import ActionEngine
from src.services.approval_request_service import ApprovalRequestService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id,
        name="Overhaul",
        code=f"OVH-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for, offering_a):
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    return await svc.create(
        name=f"Overhaul-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("75000"),
    )


@pytest.fixture
async def contact_a1(session, seeded_world):
    from src.models.contact import Contact

    c = Contact(
        org_id=seeded_world.org_a.id,
        account_id=seeded_world.account_a1.id,
        first_name="Marcus",
        last_name="Bell",
        email=f"marcus-{uuid.uuid4().hex[:6]}@techcorp.test",
    )
    session.add(c)
    await session.flush()
    return c


@pytest.fixture
def sent_emails(monkeypatch):
    """Capture engine sends at the PORT — the one exit every message crosses.

    Was `EmailService._deliver` (the raw SMTP socket), which stopped existing
    when transport moved behind the port. The assertions are unchanged: the
    port carries the same text the reviewer's edit produced.
    """
    captured: list[dict] = []

    async def _fake_send(params, *, provider_name=None, provider=None):  # noqa: ANN001
        captured.append({
            "to": ", ".join(params.to),
            "subject": params.subject,
            "body": params.text or "",
        })
        from src.notifications.email import SendResult

        return SendResult(id="test-message-id", provider=provider_name or "test")

    monkeypatch.setattr("src.services.email_service.port_send", _fake_send)
    return captured


async def _submit_follow_up(
    session, actor, *, opp, contact, owner, subject="Follow-Up: Next Steps",
    body="Hi Marcus,\n\nRecap here.\n\nBest regards,\n\n[Your Name]\nPinacca",
    trigger=None,
) -> ActionIntent:
    engine = ActionEngine(session, actor)
    return await engine.submit(
        intent_type="send_follow_up_email",
        subject_type="opportunities",
        subject_id=opp.id,
        payload={
            "opportunity_id": str(opp.id),
            "to_contact_id": str(contact.id),
            "subject": subject,
            "body_markdown": body,
            "citations": [],
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=trigger or f"test:{uuid.uuid4()}",
        rationale="test draft",
        on_behalf_of_user_id=owner.id,
    )


# ── 1. Approve-with-edit ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_amend_then_approve_sends_the_edited_text(
    session, seeded_world, actor_for, opp_a1, contact_a1, sent_emails
):
    w = seeded_world
    owner = w.user_rep_a1
    intent = await _submit_follow_up(
        session, actor_for(owner), opp=opp_a1, contact=contact_a1, owner=owner
    )
    assert intent.status == IntentStatus.PENDING_APPROVAL

    engine = ActionEngine(session, actor_for(owner))
    amended = await engine.amend_payload(
        intent.id,
        changes={
            "subject": "Follow-Up: TechCorp — edited by reviewer",
            "body_markdown": "Hi Marcus,\n\nEdited recap.\n\nBest,\n\n[Your Name]",
        },
    )
    assert amended.payload["subject"] == "Follow-Up: TechCorp — edited by reviewer"

    # The wrapper card must show the edited text too (it's what reviewers see).
    wrapper = await ApprovalRequestService(session, actor_for(owner)).get(
        intent.approval_request_id
    )
    assert wrapper.payload["subject"] == "Follow-Up: TechCorp — edited by reviewer"

    # The amendment is audited with the previous value.
    from src.models.audit_log import AuditLog

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action == "action_intent.amended")
            .where(AuditLog.entity_id == intent.id)
            .order_by(AuditLog.created_at.desc())
        )
    ).scalars().first()
    assert row is not None
    assert "subject" in (row.context or {}).get("fields", [])
    assert (row.context or {}).get("previous", {}).get("subject") == "Follow-Up: Next Steps"

    # Approve + execute → the EDITED text is what was sent.
    await ApprovalRequestService(session, actor_for(owner)).approve(
        intent.approval_request_id
    )
    executed = await ActionEngine(session, actor_for(owner)).execute_approved(intent.id)
    assert executed.status == IntentStatus.EXECUTED
    assert len(sent_emails) == 1
    assert sent_emails[0]["subject"] == "Follow-Up: TechCorp — edited by reviewer"
    assert "Edited recap." in sent_emails[0]["body"]


@pytest.mark.asyncio
async def test_amend_rejects_non_editable_fields(
    session, seeded_world, actor_for, opp_a1, contact_a1
):
    """Redirect protection: a reviewer edit may change WORDS, never the
    recipient, the deal, or the citations."""
    w = seeded_world
    owner = w.user_rep_a1
    intent = await _submit_follow_up(
        session, actor_for(owner), opp=opp_a1, contact=contact_a1, owner=owner
    )
    engine = ActionEngine(session, actor_for(owner))
    with pytest.raises(Validation):
        await engine.amend_payload(
            intent.id, changes={"to_contact_id": str(uuid.uuid4())}
        )


@pytest.mark.asyncio
async def test_amend_requires_execute_authority(
    session, seeded_world, actor_for, opp_a1, contact_a1
):
    """A peer rep (not owner / not on-behalf-of / not manager+) cannot edit
    someone else's draft."""
    w = seeded_world
    intent = await _submit_follow_up(
        session, actor_for(w.user_rep_a1), opp=opp_a1, contact=contact_a1,
        owner=w.user_rep_a1,
    )
    outsider = ActionEngine(session, actor_for(w.user_rep_a2))
    with pytest.raises(Conflict):
        await outsider.amend_payload(
            intent.id, changes={"subject": "hijacked"}
        )


@pytest.mark.asyncio
async def test_amend_after_terminal_state_conflicts(
    session, seeded_world, actor_for, opp_a1, contact_a1, sent_emails
):
    w = seeded_world
    owner = w.user_rep_a1
    intent = await _submit_follow_up(
        session, actor_for(owner), opp=opp_a1, contact=contact_a1, owner=owner
    )
    await ApprovalRequestService(session, actor_for(owner)).approve(
        intent.approval_request_id
    )
    await ActionEngine(session, actor_for(owner)).execute_approved(intent.id)
    with pytest.raises(Conflict):
        await ActionEngine(session, actor_for(owner)).amend_payload(
            intent.id, changes={"subject": "too late"}
        )


# ── 2. No placeholder sends ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_your_name_placeholder_is_signed_with_the_real_sender(
    session, seeded_world, actor_for, opp_a1, contact_a1, sent_emails
):
    w = seeded_world
    owner = w.user_rep_a1  # first_name="Rep", last_name="A1"
    intent = await _submit_follow_up(
        session, actor_for(owner), opp=opp_a1, contact=contact_a1, owner=owner
    )
    await ApprovalRequestService(session, actor_for(owner)).approve(
        intent.approval_request_id
    )
    await ActionEngine(session, actor_for(owner)).execute_approved(intent.id)
    assert len(sent_emails) == 1
    assert "[Your Name]" not in sent_emails[0]["body"]
    assert "Rep A1" in sent_emails[0]["body"]


# ── 3. Supersede + short SLA ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_new_draft_supersedes_the_pending_one(
    session, seeded_world, actor_for, opp_a1, contact_a1
):
    w = seeded_world
    owner = w.user_rep_a1
    old = await _submit_follow_up(
        session, actor_for(owner), opp=opp_a1, contact=contact_a1, owner=owner,
        subject="Old draft", trigger="test:old",
    )
    engine = ActionEngine(session, actor_for(owner))
    count = await engine.supersede_pending_sends(
        intent_type="send_follow_up_email",
        opportunity_id=opp_a1.id,
        reason="superseded by a newer draft from the latest meeting",
    )
    assert count == 1
    await session.refresh(old)
    assert old.status == IntentStatus.REJECTED
    wrapper = (
        await session.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.id == old.approval_request_id
            )
        )
    ).scalar_one()
    assert wrapper.status == "superseded"

    # And a fresh draft still submits cleanly afterwards.
    new = await _submit_follow_up(
        session, actor_for(owner), opp=opp_a1, contact=contact_a1, owner=owner,
        subject="New draft", trigger="test:new",
    )
    assert new.status == IntentStatus.PENDING_APPROVAL


@pytest.mark.asyncio
async def test_customer_visible_send_carries_a_short_sla(
    session, seeded_world, actor_for, opp_a1, contact_a1
):
    """A follow-up that says "thank you for your time today" must never sit
    approvable for a week — 1 business day, expiry at 2x via the sweep."""
    w = seeded_world
    owner = w.user_rep_a1
    intent = await _submit_follow_up(
        session, actor_for(owner), opp=opp_a1, contact=contact_a1, owner=owner
    )
    wrapper = await ApprovalRequestService(session, actor_for(owner)).get(
        intent.approval_request_id
    )
    assert wrapper.sla_due_at - wrapper.requested_at <= timedelta(days=2)


# ── 4. Informational agents never flood ────────────────────────────────────


@pytest.mark.asyncio
async def test_informational_agent_never_lands_pending_even_in_beta(
    session, seeded_world, actor_for, opp_a1
):
    from src.agents.agt_07_stale_stage import StaleStageRationaleAgent
    from src.integrations.llm.mock_adapter import MockLLMClient
    from src.models.agent_decision import AgentDecision, HitlStatus

    w = seeded_world
    agent = StaleStageRationaleAgent(
        session, actor_for(w.user_rep_a1), llm=MockLLMClient()
    )
    result = await agent.run(
        opportunity_id=opp_a1.id,
        sla_days=7,
        linked_entity_type="opportunities",
        linked_entity_id=opp_a1.id,
    )
    decision = (
        await session.execute(
            select(AgentDecision).where(AgentDecision.id == result.decision_id)
        )
    ).scalar_one()
    # Default gate is BETA — an informational narrator must STILL not create
    # a pending approval row nobody can meaningfully act on (the flood).
    assert decision.hitl_status == HitlStatus.NOT_REQUIRED
    assert result.hitl_required is False


@pytest.mark.asyncio
async def test_scan_supersedes_prior_pending_nudges_for_the_same_opp(
    session, seeded_world, actor_for, opp_a1
):
    from src.jobs.tasks import _supersede_pending_nudges
    from src.models.agent_decision import AgentDecision, HitlStatus
    from src.services.notification_service import NotificationService

    w = seeded_world
    for _ in range(2):  # yesterday's + the day before's nudges, still pending
        session.add(
            AgentDecision(
                org_id=w.org_a.id,
                agent_id="AGT-07",
                agent_version="1.0",
                triggered_by="system",
                input_summary="stale nudge",
                output={"rationale": "stuck"},
                confidence=0.5,
                rationale="stuck",
                latency_ms=1,
                llm_provider="mock",
                llm_cost_usd=Decimal("0"),
                hitl_status=HitlStatus.PENDING,
                linked_entity_type="opportunities",
                linked_entity_id=opp_a1.id,
            )
        )
    await session.flush()

    svc = NotificationService(session, actor_for(w.user_rep_a1))
    flipped = await _supersede_pending_nudges(svc, opp_a1.id)
    assert flipped == 2

    rows = (
        await session.execute(
            select(AgentDecision).where(
                AgentDecision.agent_id == "AGT-07",
                AgentDecision.linked_entity_id == opp_a1.id,
            )
        )
    ).scalars().all()
    assert all(r.hitl_status == HitlStatus.NOT_REQUIRED for r in rows)
