"""Action Execution Engine — handler-level Iron Rule 4 + relationship guards.

The engine is the ONLY agent mutation path, so its handlers must hold the
full guard set themselves (defense in depth — a forged or drifted payload
must fail at execution, whatever the submit path validated):

  * subject/FK reads go through the SCOPED services (region + partner
    overlay), not bare org checks;
  * a proposal send executes only for the quote that belongs to the subject
    deal;
  * a customer send goes only to a recipient CONNECTED to the deal — a
    contact of the deal's account, or a logged meeting participant on the
    deal (the J001 zero-input case).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import NotFound, Validation
from src.models.action_intent import IntentStatus
from src.models.quote import QuoteStatus
from src.services.action_engine import ActionEngine
from src.services.approval_request_service import ApprovalRequestService
from src.services.opportunity_service import OpportunityService
from src.services.quote_service import QuoteService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Guard", code=f"GRD-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


async def _opp(session, actor_for, w, offering, *, account, region, name="Guard"):
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"{name}-{uuid.uuid4().hex[:6]}",
        account_id=account.id,
        service_offering_id=offering.id,
        region_id=region.id,
        tcv_currency="USD",
        tcv_amount=Decimal("100000"),
    )


async def _contact(session, org_id, account_id):
    from src.models.contact import Contact

    c = Contact(
        org_id=org_id, account_id=account_id, first_name="Guard",
        last_name="Case", email=f"g-{uuid.uuid4().hex[:6]}@x.test",
    )
    session.add(c)
    await session.flush()
    return c


@pytest.mark.asyncio
async def test_send_proposal_quote_must_belong_to_subject_deal(
    session, seeded_world, actor_for, offering_a, captured_emails
):
    """A forged/drifted payload pairing deal A with deal B's quote must fail
    at execution — and nothing is sent, no quote flips to SENT."""
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp_a = await _opp(session, actor_for, w, offering_a, account=w.account_a1, region=w.region_a1, name="A")
    opp_b = await _opp(session, actor_for, w, offering_a, account=w.account_a1, region=w.region_a1, name="B")
    contact = await _contact(session, w.org_a.id, w.account_a1.id)
    quote_b = await QuoteService(session, rep).create_draft(
        opportunity_id=opp_b.id, amount=Decimal("50000"), currency="USD",
        narrative="B's quote",
    )

    engine = ActionEngine(session, rep)
    intent = await engine.submit(
        intent_type="send_proposal",
        subject_type="opportunities",
        subject_id=opp_a.id,  # subject: deal A
        payload={
            "quote_id": str(quote_b.id),  # forged: deal B's quote
            "opportunity_id": str(opp_a.id),
            "to_contact_id": str(contact.id),
            "subject": "Proposal",
            "body_markdown": "See attached.",
        },
        actor_kind="agent",
        actor_agent_id="platform",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="forged pairing",
    )
    await ApprovalRequestService(session, rep).approve(intent.approval_request_id)
    with pytest.raises(Validation):
        await engine.execute_approved(intent.id)
    assert captured_emails == []
    assert (
        await QuoteService(session, rep).get(quote_b.id)
    ).status == QuoteStatus.DRAFT


@pytest.mark.asyncio
async def test_customer_send_recipient_must_be_connected_to_deal(
    session, seeded_world, actor_for, offering_a, captured_emails
):
    """A follow-up may only go to a recipient connected to the deal: a
    contact of the deal's account, or a logged meeting participant on the
    deal (J001). An unrelated account's contact is refused."""
    from datetime import UTC, datetime

    from src.models.activity_transcript import Activity, ActivityType

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp = await _opp(session, actor_for, w, offering_a, account=w.account_a1, region=w.region_a1)
    stranger = await _contact(session, w.org_a.id, w.account_a2.id)

    engine = ActionEngine(session, rep)
    intent = await engine.submit(
        intent_type="send_follow_up_email",
        subject_type="opportunities",
        subject_id=opp.id,
        payload={
            "opportunity_id": str(opp.id),
            "to_contact_id": str(stranger.id),
            "subject": "Follow-up",
            "body_markdown": "Thanks for the meeting.",
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="draft",
    )
    await ApprovalRequestService(session, rep).approve(intent.approval_request_id)
    with pytest.raises(Validation):
        await engine.execute_approved(intent.id)
    assert captured_emails == []

    # Once the stranger is a LOGGED participant on the deal (the J001
    # zero-input case: the person in the room), the send is legitimate.
    session.add(
        Activity(
            org_id=w.org_a.id,
            activity_type=ActivityType.MEETING,
            subject="Meeting (auto-anchored by the Scribe)",
            occurred_at=datetime.now(UTC),
            account_id=w.account_a1.id,
            contact_id=stranger.id,
            opportunity_id=opp.id,
        )
    )
    await session.flush()
    intent2 = await engine.submit(
        intent_type="send_follow_up_email",
        subject_type="opportunities",
        subject_id=opp.id,
        payload={
            "opportunity_id": str(opp.id),
            "to_contact_id": str(stranger.id),
            "subject": "Follow-up (participant)",
            "body_markdown": "Thanks for joining.",
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="draft",
    )
    await ApprovalRequestService(session, rep).approve(intent2.approval_request_id)
    executed = await engine.execute_approved(intent2.id)
    assert executed.status == IntentStatus.EXECUTED
    assert len(captured_emails) == 1 and captured_emails[0]["to"] == stranger.email


@pytest.mark.asyncio
async def test_create_task_entity_must_be_visible(
    session, seeded_world, actor_for, offering_a
):
    """A task can only anchor to an entity the executing human can SEE —
    a cross-org (or otherwise invisible) entity_id fails 404-shaped."""
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp = await _opp(session, actor_for, w, offering_a, account=w.account_a1, region=w.region_a1)

    engine = ActionEngine(session, rep)
    with pytest.raises(NotFound):
        await engine.submit(
            intent_type="create_task",
            subject_type="opportunities",
            subject_id=opp.id,
            payload={
                "entity_type": "opportunities",
                "entity_id": str(uuid.uuid4()),  # invisible/nonexistent
                "title": "Anchored nowhere",
            },
            actor_kind="agent",
            actor_agent_id="scribe",
            trigger_ref=f"test:{uuid.uuid4()}",
            rationale="tag approved",
            pre_approved_by=w.user_rep_a1.id,
        )


async def _transcript(session, org_id):
    from datetime import UTC, datetime

    from src.models.activity_transcript import MeetingTranscript, RecordingProvider

    t = MeetingTranscript(
        org_id=org_id,
        provider=RecordingProvider.MANUAL_UPLOAD,
        recorded_at=datetime.now(UTC),
        participants=[],
        transcript_text="Guard case notes.",
        consent_captured=True,
    )
    session.add(t)
    await session.flush()
    return t


@pytest.mark.asyncio
async def test_link_meeting_to_deal_contact_must_belong_to_opportunity_account(
    session, seeded_world, actor_for, offering_a
):
    """A forged/drifted payload pairing deal A (account_a1) with a contact
    from an unrelated account (account_a2) must fail — not just an org-level
    check. An unrelated-account contact corrupts the buying committee and
    becomes the Activity's contact_id (and thus a future send recipient)."""
    from src.models.activity_transcript import Activity

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp = await _opp(session, actor_for, w, offering_a, account=w.account_a1, region=w.region_a1)
    stranger = await _contact(session, w.org_a.id, w.account_a2.id)
    transcript = await _transcript(session, w.org_a.id)

    engine = ActionEngine(session, rep)
    with pytest.raises(Validation):
        await engine.submit(
            intent_type="link_meeting_to_deal",
            subject_type="meeting_transcripts",
            subject_id=transcript.id,
            payload={
                "transcript_id": str(transcript.id),
                "opportunity_id": str(opp.id),
                "account_id": str(opp.account_id),
                "contact_ids": [str(stranger.id)],
                "primary_contact_id": str(stranger.id),
            },
            actor_kind="agent",
            actor_agent_id="scribe",
            trigger_ref=f"test:{uuid.uuid4()}",
            rationale="forged pairing",
        )
    anchored = (
        await session.execute(
            select(Activity).where(
                Activity.transcript_id == transcript.id
            )
        )
    ).scalars().all()
    assert anchored == []


@pytest.mark.asyncio
async def test_create_cs_handoff_account_must_match_opportunity_account(
    session, seeded_world, actor_for, offering_a
):
    """A forged/drifted payload pairing deal A (account_a1) with an
    unrelated account_id (account_a2) must fail — the handoff's account must
    be the opportunity's OWN account, not merely any account visible in the
    actor's org (same-region, so the existing region guard can't be the one
    catching this — it must be the account/opportunity relationship itself)."""
    from src.models.account import Account
    from src.models.customer_success_handoff import CustomerSuccessHandoff

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp = await _opp(session, actor_for, w, offering_a, account=w.account_a1, region=w.region_a1)
    other_account = Account(
        org_id=w.org_a.id, name="Other Co", normalized_name=f"other-{uuid.uuid4().hex[:6]}",
        region_id=w.region_a1.id,  # SAME region as opp's account — isolates the check
    )
    session.add(other_account)
    await session.flush()

    engine = ActionEngine(session, rep)
    with pytest.raises(Validation):
        await engine.submit(
            intent_type="create_cs_handoff",
            subject_type="opportunities",
            subject_id=opp.id,
            payload={
                "opportunity_id": str(opp.id),
                "account_id": str(other_account.id),  # forged: unrelated account
                "summary": "Won — hand off to CS.",
            },
            actor_kind="agent",
            actor_agent_id="platform",
            trigger_ref=f"test:{uuid.uuid4()}",
            rationale="forged pairing",
        )
    handoff = (
        await session.execute(
            select(CustomerSuccessHandoff).where(
                CustomerSuccessHandoff.opportunity_id == opp.id
            )
        )
    ).scalars().first()
    assert handoff is None


@pytest.mark.asyncio
async def test_out_of_scope_manager_cannot_execute_against_invisible_deal(
    session, seeded_world, actor_for, offering_a, captured_emails
):
    """approver_may_execute lets any manager+ release a customer send, but the
    handler's scoped read must still 404 a deal outside the manager's SCOPE — a
    manager cannot action a deal they cannot see."""
    from src.models.user import User, UserRole

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp = await _opp(session, actor_for, w, offering_a, account=w.account_a1, region=w.region_a1)
    contact = await _contact(session, w.org_a.id, w.account_a1.id)

    engine = ActionEngine(session, rep)
    intent = await engine.submit(
        intent_type="send_follow_up_email",
        subject_type="opportunities",
        subject_id=opp.id,
        payload={
            "opportunity_id": str(opp.id),
            "to_contact_id": str(contact.id),
            "subject": "Follow-up",
            "body_markdown": "Thanks.",
        },
        actor_kind="agent",
        actor_agent_id="scribe",
        trigger_ref=f"test:{uuid.uuid4()}",
        rationale="draft",
    )

    # Another ORG's manager, not another region's. Managers became cross-region
    # on 2026-08-12, so a region-based outsider now legitimately sees this deal
    # and could not demonstrate the guard. Tenancy is the boundary that did not
    # move, and the guarantee is the same one: a manager cannot action a deal
    # their scoped read cannot return.
    mgr_r2 = User(
        org_id=w.org_b.id, email=f"mgr-b-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Mgr", last_name="OtherOrg", role=UserRole.SALES_MANAGER,
        region_id=w.region_b1.id,
    )
    session.add(mgr_r2)
    await session.flush()

    await ApprovalRequestService(session, rep).approve(intent.approval_request_id)
    with pytest.raises(NotFound):
        await ActionEngine(session, actor_for(mgr_r2)).execute_approved(intent.id)
    assert captured_emails == []
