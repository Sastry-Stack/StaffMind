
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
        subject_id=opp_a.id,
        payload={
            "quote_id": str(quote_b.id),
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
                "entity_id": str(uuid.uuid4()),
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
    from src.models.account import Account
    from src.models.customer_success_handoff import CustomerSuccessHandoff

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp = await _opp(session, actor_for, w, offering_a, account=w.account_a1, region=w.region_a1)
    other_account = Account(
        org_id=w.org_a.id, name="Other Co", normalized_name=f"other-{uuid.uuid4().hex[:6]}",
        region_id=w.region_a1.id,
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
                "account_id": str(other_account.id),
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
