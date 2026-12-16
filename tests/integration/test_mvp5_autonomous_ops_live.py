"""MVP-5 — Autonomous Revenue Operations, proven end-to-end on real Postgres.

One overnight cycle: compose the specialists → decide escalations by policy →
persist the cycle memory → route escalations as governed notifications → and
prove every downstream surface reflects it (Mission Control block, Ask StaffMind
memory, the owner's Today, the audit trail, per-persona briefs). Humans wake up
to prepared, prioritized, explained work — nothing recomputed.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied
from src.models.account import AccountStatus
from src.models.activity_transcript import ActionItem, ActionItemStatus
from src.models.approval_request import ApprovalRequest
from src.models.operations_review import OperationsReview
from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.services.autonomous_ops_service import AutonomousOpsService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _seed_business(session, w, rep):
    """An at-risk customer + a past-SLA approval — enough to force escalations
    of two different personas (customer_success and revops/cro)."""
    off = ServiceOffering(org_id=w.org_a.id, name="OPS", code=f"OPS-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    # A won → active customer that has gone quiet with an overdue commitment
    # and a renewal in-window ⇒ at-risk health ⇒ escalation.
    won = await OpportunityService(session, rep).create(
        name=f"Won-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("400000"), probability_pct=100,
    )
    won.close_outcome = CloseOutcome.WON
    won.contract_status = "executed"
    won.contract_id = "CLM-OPS-1"
    won.contract_value = Decimal("400000")
    won.contract_currency = "USD"
    won.contract_renewal_date = date.today() + timedelta(days=30)
    won.contract_expiration_date = date.today() + timedelta(days=30)
    w.account_a1.account_status = AccountStatus.ACTIVE_CUSTOMER
    # Cold customer: last touch 80 days ago, no exec engagement, three overdue
    # commitments ⇒ health at_risk (<50) ⇒ customer_at_risk escalation.
    from src.models.activity_transcript import Activity, ActivityType

    session.add(Activity(
        org_id=w.org_a.id, activity_type=ActivityType.EMAIL, subject="Old check-in",
        occurred_at=datetime.now(UTC) - timedelta(days=80), account_id=w.account_a1.id,
    ))
    for i in range(3):
        session.add(ActionItem(
            org_id=w.org_a.id, opportunity_id=won.id, owner_user_id=w.user_rep_a1.id,
            description=f"Overdue deliverable {i}",
            due_date=date.today() - timedelta(days=10 + i), status=ActionItemStatus.OPEN,
        ))
    # A pending approval already past its SLA ⇒ approvals_past_sla escalation.
    session.add(ApprovalRequest(
        org_id=w.org_a.id, request_type="intent.send_proposal", entity_type="opportunities",
        entity_id=won.id, payload={}, rationale="Proposal awaiting sign-off",
        status="pending", approver_role_required="sales_manager",
        requested_by_user_id=w.user_rep_a1.id,
        requested_at=datetime.now(UTC) - timedelta(hours=48),
        sla_due_at=datetime.now(UTC) - timedelta(hours=24),
    ))
    await session.flush()
    return won


@pytest.mark.asyncio
async def test_nightly_cycle_composes_escalates_persists_and_routes(
    session, seeded_world, actor_for
):
    from sqlalchemy import select

    from src.models.agent_decision import Notification
    from src.models.audit_log import AuditLog

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    await _seed_business(session, w, rep)

    # THE CYCLE — run as the system/leadership actor (as the Celery beat does).
    exec_actor = actor_for(w.user_exec_a)
    review = await AutonomousOpsService(session, exec_actor).run_cycle(
        trigger="nightly_cadence"
    )

    # Memory persisted with a composed summary + narrative + escalations.
    assert isinstance(review, OperationsReview)
    assert review.trigger == "nightly_cadence"
    assert review.narrative
    codes = set(review.summary["escalation_codes"])
    assert "customer_at_risk" in codes
    assert "approvals_past_sla" in codes
    # Every escalation is complete + explained.
    for e in review.escalations:
        assert e["why"] and e["evidence"] and e["expected_outcome"] and e["suggested_action"]
        assert e["audience"]

    # First cycle ⇒ honest "no baseline" diff.
    assert review.changed_since_prev["baseline"] is False

    # Escalations were ROUTED as governed notifications (never silent).
    notifs = (await session.execute(
        select(Notification).where(Notification.org_id == w.org_a.id)
    )).scalars().all()
    ops_notifs = [n for n in notifs if n.title.startswith("[Ops]")]
    assert ops_notifs
    # The at-risk customer's owner (the operator) was notified.
    assert any(n.recipient_user_id == w.user_rep_a1.id for n in ops_notifs)

    # The cycle is audited.
    audits = (await session.execute(
        select(AuditLog).where(
            AuditLog.org_id == w.org_a.id,
            AuditLog.action == "autonomous_ops.cycle_completed",
        )
    )).scalars().all()
    assert audits and audits[0].context["escalations"] >= 2


@pytest.mark.asyncio
async def test_second_cycle_diffs_and_persona_briefs(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    await _seed_business(session, w, rep)
    exec_actor = actor_for(w.user_exec_a)
    svc = AutonomousOpsService(session, exec_actor)

    await svc.run_cycle(trigger="nightly_cadence")
    second = await svc.run_cycle(trigger="nightly_cadence")
    # Now there IS a baseline to compare against.
    assert second.changed_since_prev["baseline"] is True

    # Prepared per-persona briefs — CS sees only customer escalations.
    cs = await svc.persona_brief("customer_success")
    assert cs["prepared"] is True
    cs_codes = {e["code"] for e in cs["escalations"]}
    assert cs_codes and cs_codes <= {"customer_at_risk", "renewal_at_risk"}
    # RevOps sees the approval escalation, not the customer one.
    revops = await svc.persona_brief("revops")
    revops_codes = {e["code"] for e in revops["escalations"]}
    assert "approvals_past_sla" in revops_codes
    assert "customer_at_risk" not in revops_codes


@pytest.mark.asyncio
async def test_mission_control_staffmind_and_gating(session, seeded_world, actor_for):
    from src.services.ask_staffmind_service import AskStaffMindService
    from src.services.mission_control_service import MissionControlService

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    await _seed_business(session, w, rep)
    exec_actor = actor_for(w.user_exec_a)
    await AutonomousOpsService(session, exec_actor).run_cycle(trigger="nightly_cadence")

    # Mission Control renders the autonomous-ops block (composed, verbatim).
    mc = await MissionControlService(session, exec_actor).briefing()
    block = mc["blocks"]["autonomous_ops"]
    assert block["available"] is True
    assert block["narrative"]
    assert block["escalations"]

    # The shared operations_review tool answers "what changed" from the
    # memory, with citations (tools live on AgentReadTools — ADR-009).
    from src.services.agent_read_tools import AgentReadTools

    rows = await AgentReadTools(session, exec_actor)._tool_operations_review({})
    assert rows and all(r.get("cite") for r in rows)
    assert any(r["label"] == "Latest overnight cycle" for r in rows)

    # A rep is gated out of autonomous operations (honest refusal, no leak).
    with pytest.raises(PermissionDenied):
        await AutonomousOpsService(session, rep).run_cycle(trigger="on_demand")
    rep_rows = await AgentReadTools(session, rep)._tool_operations_review({})
    assert rep_rows[0]["label"] == "Leadership only"


@pytest.mark.asyncio
async def test_escalations_reach_the_owners_today(session, seeded_world, actor_for):
    """Update Today: the routed escalation notification surfaces in the
    owner's front door (the existing unread-digest path — one brain)."""
    from src.services.today_service import TodayService

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    await _seed_business(session, w, rep)
    await AutonomousOpsService(session, actor_for(w.user_exec_a)).run_cycle(
        trigger="nightly_cadence"
    )

    q = await TodayService(session, rep).queue()
    items = q["primary"] + q["more"]
    # The owner's Today reflects the new operational notifications.
    assert any(i["type"] == "what_changed" for i in items)
