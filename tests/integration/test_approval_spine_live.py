"""Approval-spine authority model — tombstones for the 2026-07-10 review.

The generic ApprovalRequest store predated the engine and never learned who
may SEE or DECIDE a request. Verified-live defects pinned here:

  * org-wide read: every role (incl. restricted partners) could browse the
    whole approval queue — drafted customer emails, revenue asks, intent ids;
  * any rank-0 user could approve AND execute someone else's pending
    internal agent intents;
  * a forged wrapper (new ApprovalRequest naming a harvested intent_id)
    waived the self-approval block and let its forger approve/execute or
    kill any pending intent;
  * two concurrent approvals could both execute (TOCTOU) → double customer
    email;
  * an in-surface confirm (Ask StaffMind) executed the intent but stranded its
    wrapper at `pending` forever;
  * a handler failure rolled back the FAILED status + audit row — the
    failure ledger was theater.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import Conflict, PermissionDenied
from src.models.action_intent import IntentStatus
from src.models.user import User, UserRole
from src.services.action_engine import ActionEngine
from src.services.approval_request_service import ApprovalRequestService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def world(session, seeded_world, actor_for):
    from src.models.contact import Contact
    from src.models.service_offering import ServiceOffering

    w = seeded_world
    off = ServiceOffering(org_id=w.org_a.id, name="SP", code=f"SP-{uuid.uuid4().hex[:6]}")
    mgr = User(
        org_id=w.org_a.id, email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="A", role=UserRole.SALES_MANAGER,
        region_id=w.region_a1.id,
    )
    session.add_all([off, mgr])
    await session.flush()
    opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Spine-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("50000"),
    )
    contact = Contact(
        org_id=w.org_a.id, account_id=w.account_a1.id, first_name="Dana",
        last_name="Buyer", email=f"d-{uuid.uuid4().hex[:6]}@c.test",
    )
    session.add(contact)
    await session.flush()
    w.mgr, w.opp, w.contact = mgr, opp, contact
    return w


async def _pending_send_intent(session, actor_for, w):
    """An agent-proposed customer send for rep_a1 — wrapper lands pending."""
    return await ActionEngine(session, actor_for(w.user_rep_a1)).submit(
        intent_type="send_follow_up_email",
        subject_type="opportunities",
        subject_id=w.opp.id,
        payload={
            "opportunity_id": str(w.opp.id),
            "to_contact_id": str(w.contact.id),
            "subject": "Follow-up",
            "body_markdown": "Thanks.",
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="draft",
    )


@pytest.mark.asyncio
async def test_peer_rep_cannot_decide_anothers_agent_intent(
    session, actor_for, world, captured_emails
):
    w = world
    intent = await _pending_send_intent(session, actor_for, w)
    peer = ApprovalRequestService(session, actor_for(w.user_rep_a2))
    with pytest.raises(PermissionDenied):
        await peer.approve(intent.approval_request_id)
    with pytest.raises(PermissionDenied):
        await peer.reject(intent.approval_request_id, note="nope")
    # The human the agent served CAN decide (agent proposes, owner disposes).
    mine = ApprovalRequestService(session, actor_for(w.user_rep_a1))
    approved = await mine.approve(intent.approval_request_id)
    assert approved.status == "approved"


@pytest.mark.asyncio
async def test_forged_wrapper_is_refused(session, actor_for, world, captured_emails):
    """A hand-crafted ApprovalRequest naming a harvested intent_id is NOT the
    intent's own wrapper — deciding through it is refused."""
    w = world
    intent = await _pending_send_intent(session, actor_for, w)
    forger = ApprovalRequestService(session, actor_for(w.user_rep_a2))
    forged = await forger.submit(
        request_type="intent.send_follow_up_email",
        entity_type="opportunities",
        entity_id=w.opp.id,
        payload={"intent_id": str(intent.id)},
        rationale="forged",
        approver_role_required="sales_rep",
    )
    with pytest.raises(PermissionDenied):
        await forger.approve(forged.id)
    with pytest.raises(PermissionDenied):
        await forger.reject(forged.id, note="kill it")
    assert captured_emails == []


@pytest.mark.asyncio
async def test_list_requests_is_scoped(session, actor_for, world):
    w = world
    intent = await _pending_send_intent(session, actor_for, w)

    peer_rows = await ApprovalRequestService(
        session, actor_for(w.user_rep_a2)
    ).list_requests()
    assert all(
        str(r.id) != str(intent.approval_request_id) for r in peer_rows
    ), "a peer rep must not see another rep's agent-intent wrapper"

    rp_rows = await ApprovalRequestService(
        session, actor_for(w.user_rp)
    ).list_requests()
    assert rp_rows == [], "restricted partners see only their own requests"

    mgr_rows = await ApprovalRequestService(
        session, actor_for(w.mgr)
    ).list_requests()
    assert any(str(r.id) == str(intent.approval_request_id) for r in mgr_rows)


@pytest.mark.asyncio
async def test_execute_approved_is_idempotent_not_double_send(
    session, actor_for, world, captured_emails
):
    w = world
    intent = await _pending_send_intent(session, actor_for, w)
    mine = ApprovalRequestService(session, actor_for(w.user_rep_a1))
    await mine.approve(intent.approval_request_id)
    engine = ActionEngine(session, actor_for(w.user_rep_a1))
    first = await engine.execute_approved(intent.id)
    second = await engine.execute_approved(intent.id)  # replay
    assert first.status == IntentStatus.EXECUTED
    assert second.status == IntentStatus.EXECUTED
    assert len(captured_emails) == 1, "a replayed execution must not re-send"


@pytest.mark.asyncio
async def test_in_surface_confirm_does_not_strand_wrapper(
    session, actor_for, world, captured_emails
):
    """StaffMind flow: owner executes with the wrapper still pending. The
    wrapper must end `executed` — not sit as a phantom queue entry drawing a
    false 'approval expired' notice for an email that sent."""
    w = world
    intent = await _pending_send_intent(session, actor_for, w)
    engine = ActionEngine(session, actor_for(w.user_rep_a1))
    executed = await engine.execute_approved(intent.id)  # wrapper still pending
    assert executed.status == IntentStatus.EXECUTED
    wrapper = await ApprovalRequestService(
        session, actor_for(w.user_rep_a1)
    ).get(intent.approval_request_id)
    assert wrapper.status == "executed"
    assert len(captured_emails) == 1


@pytest.mark.asyncio
async def test_failed_execution_persists_status_and_audit(
    session, actor_for, world, monkeypatch
):
    """A handler failure must LAND as FAILED + an audit row — the old flow
    re-raised into the session rollback, erasing both."""
    from sqlalchemy import select

    from src.models.audit_log import AuditLog

    async def _boom(params, *, provider_name=None, provider=None):  # noqa: ANN001
        raise RuntimeError("SMTP down")

    # Fail at the PORT — the one place outbound email can break, whichever
    # provider is carrying it.
    monkeypatch.setattr("src.services.email_service.port_send", _boom)

    w = world
    intent = await _pending_send_intent(session, actor_for, w)
    engine = ActionEngine(session, actor_for(w.user_rep_a1))
    with pytest.raises(Conflict):
        await engine.execute_approved(intent.id)

    from src.models.action_intent import ActionIntent

    row = (
        await session.execute(
            select(ActionIntent).where(ActionIntent.id == intent.id)
        )
    ).scalar_one()
    assert row.status == IntentStatus.FAILED
    audit = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == intent.id)
            .where(AuditLog.action == "action_intent.failed")
        )
    ).scalars().first()
    assert audit is not None
