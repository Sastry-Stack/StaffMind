"""CUSTOMER JOURNEY 001 — meeting → customer, zero-input selling.

The benchmark demo, proven end-to-end on real Postgres: a seller finishes
a meeting and does almost nothing else. This test drives the WHOLE chain
through the existing AI organization — no new employees, no parallel
workflow, every mutation through the Action Execution Engine:

  transcript ingested (consent-gated)
    → Scribe auto-ANCHORS it to the open deal (participant → contact → opp)
    → summary persisted via the engine (auto)
    → commitments extracted as HITL tags (PENDING)
    → Deal Coach reassesses (event-driven)
    → customer follow-up DRAFTED, queued for the owner's approval (L1 floor)
    → the item surfaces on the owner's Today
    → owner APPROVES → engine EXECUTES the send → email leaves
    → audit + owner notification recorded

Also proves the honesty rules: no participant match, or an ambiguous
deal, produces an AUDITED skip and NO anchor — never a guess (the human
HITL tag-resolution path remains the fallback).
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.integrations.llm.base import LLMResponse
from src.integrations.llm.mock_adapter import MockLLMClient
from src.models.action_intent import ActionIntent, IntentStatus
from src.models.activity_transcript import (
    Activity,
    ActivityType,
    TagType,
    TranscriptTag,
)
from src.models.audit_log import AuditLog
from src.models.contact import Contact
from src.models.deal_assessment import DealAssessment
from src.models.service_offering import ServiceOffering
from src.services.action_engine import ActionEngine
from src.services.approval_request_service import ApprovalRequestService
from src.services.notification_service import NotificationService
from src.services.opportunity_service import OpportunityService
from src.services.today_service import TodayService
from src.services.transcript_service import TranscriptService

pytestmark = pytest.mark.integration

CUSTOMER_EMAIL = "dana.buyer@customer.test"


# ── A deterministic LLM: valid JSON per call, routed by system prompt ──────
class _StubLLM(MockLLMClient):
    async def complete(
        self, *, system, messages, max_tokens=1024, temperature=0.2, tools=None
    ) -> LLMResponse:
        s = system.lower()
        if "action items" in s:
            content = json.dumps(
                {
                    "items": [
                        {
                            "description": "Send the security whitepaper",
                            "owner_name": "Us",
                            "owner_role": "us",
                            "due_date_iso": None,
                            "evidence_quote": "we'll send the doc",
                        },
                        {
                            "description": "Customer to confirm budget",
                            "owner_name": "Them",
                            "owner_role": "them",
                            "due_date_iso": None,
                            "evidence_quote": "we'll check budget",
                        },
                    ]
                }
            )
        elif "knowledge tags" in s:
            content = json.dumps(
                {
                    "tags": [
                        {
                            "tag_type": "decision",
                            "tag_content": "Move to pilot",
                            "confidence": 0.8,
                            "evidence_quote": "let's pilot",
                        }
                    ]
                }
            )
        elif "follow-up" in s:
            content = json.dumps(
                {
                    "subject": "Great meeting — next steps",
                    "body_markdown": "Thanks for your time. Next: security doc.",
                }
            )
        elif "summarise" in s:
            content = json.dumps(
                {
                    "summary_markdown": "Discussed rollout and pricing.",
                    "key_decisions": ["Proceed to pilot"],
                    "risks": ["Budget approval pending"],
                }
            )
        else:  # coach narration etc. — deterministic fallback handles empty
            content = "{}"
        return LLMResponse(
            content=content,
            confidence=0.9,
            rationale="stub",
            model="stub-1",
            provider="mock",
            input_tokens=10,
            output_tokens=20,
            cost_usd=Decimal("0.0"),
            latency_ms=1,
        )


@pytest.fixture
def stub_llm(monkeypatch):
    stub = _StubLLM()
    monkeypatch.setattr("src.integrations.llm.get_llm_client", lambda: stub)
    return stub


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="J1", code=f"J1-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _contact(session, org_id, account_id, email=CUSTOMER_EMAIL):
    c = Contact(
        org_id=org_id,
        account_id=account_id,
        first_name="Dana",
        last_name="Buyer",
        email=email,
    )
    session.add(c)
    await session.flush()
    return c


async def _open_opp(session, actor_for, w, offering, *, name=None):
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=name or f"Pilot-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("250000"),
        probability_pct=40,
        has_promise=True,
    )


async def _ingest_meeting(session, actor, *, participants):
    svc = TranscriptService(session, actor)
    outcome = await svc.ingest(
        meeting_id=f"mtg-{uuid.uuid4().hex[:8]}",
        provider="teams_native",
        recording_url=None,
        transcript_url=None,
        occurred_at=None,
        participants=participants,
        consent_captured=True,
        consent_evidence_ref="rec-consent-ok",
    )
    tid = uuid.UUID(outcome["transcript_id"])
    t = await svc.get(tid)
    # Inline the transcript text so process() doesn't call a provider fetch.
    t.transcript_text = "Dana: let's pilot. Us: we'll send the security doc."
    await session.flush()
    return tid


@pytest.mark.asyncio
async def test_full_journey_meeting_to_customer(
    session, seeded_world, actor_for, stub_llm, captured_emails
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    contact = await _contact(session, w.org_a.id, w.account_a1.id)
    # Open deal with NO primary contact — the meeting participant IS the
    # contact, and the journey must still work (fallback recipient).
    opp = await _open_opp(session, actor_for, w, offering)
    assert opp.primary_contact_id is None

    tid = await _ingest_meeting(
        session,
        actor_for(w.user_exec_a),
        participants=[{"email": CUSTOMER_EMAIL, "name": "Dana Buyer"}],
    )

    # The overnight AI organization does its work (system/leadership actor).
    proc_actor = actor_for(w.user_exec_a)
    result = await TranscriptService(session, proc_actor).process(tid)
    assert result["summary_saved"] == 1
    assert result["follow_up_drafted"] == 1

    # 1) Meeting AUTO-ANCHORED to the deal — no manual StaffMind entry.
    anchor = (
        await session.execute(
            select(Activity).where(Activity.transcript_id == tid)
        )
    ).scalars().all()
    assert len(anchor) == 1
    assert anchor[0].opportunity_id == opp.id
    assert anchor[0].contact_id == contact.id
    assert anchor[0].activity_type == ActivityType.MEETING
    assert anchor[0].extracted_by_agent is True

    # 2) Summary persisted through the engine (auto internal artifact).
    t = await TranscriptService(session, proc_actor).get(tid)
    assert t.summary_json and t.summary_json.get("summary_markdown")
    summary_intent = (
        await session.execute(
            select(ActionIntent).where(
                ActionIntent.org_id == w.org_a.id,
                ActionIntent.intent_type == "record_meeting_summary",
            )
        )
    ).scalars().first()
    assert summary_intent is not None
    assert summary_intent.status == IntentStatus.EXECUTED

    # 3) Commitments extracted as HITL tags, PENDING (never auto-mutated).
    ai_tags = (
        await session.execute(
            select(TranscriptTag).where(
                TranscriptTag.transcript_id == tid,
                TranscriptTag.tag_type == TagType.ACTION_ITEM,
            )
        )
    ).scalars().all()
    assert len(ai_tags) >= 1
    assert all(str(tag.approval_status.value) == "pending" for tag in ai_tags)

    # 4) Deal Coach reassessed the deal (event-driven, trigger=meeting_processed).
    assessment = (
        await session.execute(
            select(DealAssessment).where(DealAssessment.opportunity_id == opp.id)
        )
    ).scalars().first()
    assert assessment is not None
    assert assessment.trigger == "meeting_processed"

    # 5) Customer follow-up drafted and queued for approval (L1 floor).
    send_intent = (
        await session.execute(
            select(ActionIntent).where(
                ActionIntent.org_id == w.org_a.id,
                ActionIntent.intent_type == "send_follow_up_email",
            )
        )
    ).scalars().first()
    assert send_intent is not None
    assert send_intent.status == IntentStatus.PENDING_APPROVAL
    assert send_intent.approval_request_id is not None

    # 6) The item is on the deal OWNER's Today (governance surfaced).
    today = await TodayService(session, actor_for(w.user_rep_a1)).queue()
    all_items = today["primary"] + today["more"]
    assert any(it.get("type") == "approval" for it in all_items)

    # 7) Owner approves → engine EXECUTES → the email actually leaves.
    approver = actor_for(w.user_rep_a1)
    await ApprovalRequestService(session, approver).approve(
        send_intent.approval_request_id
    )
    executed = await ActionEngine(session, approver).execute_approved(send_intent.id)
    assert executed.status == IntentStatus.EXECUTED
    assert len(captured_emails) == 1
    assert captured_emails[0]["to"] == CUSTOMER_EMAIL

    # 8) Auditable + owner notified — nothing silent.
    audit_actions = set(
        (
            await session.execute(
                select(AuditLog.action).where(AuditLog.org_id == w.org_a.id)
            )
        ).scalars().all()
    )
    assert "transcript.processed" in audit_actions
    assert "action_intent.executed" in audit_actions
    notes = await NotificationService(session, approver).list_mine()
    assert any("meeting" in (n.title or "").lower() for n in notes)


@pytest.mark.asyncio
async def test_no_contact_match_skips_anchor_honestly(
    session, seeded_world, actor_for, stub_llm, captured_emails
):
    """A meeting with a participant who matches no StaffMind contact must NOT be
    anchored to a guess — audited skip, no Activity, no follow-up."""
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    await _open_opp(session, actor_for, w, offering)  # an open deal exists...
    tid = await _ingest_meeting(
        session,
        actor_for(w.user_exec_a),
        participants=[{"email": "stranger@nowhere.test", "name": "Stranger"}],
    )
    result = await TranscriptService(session, actor_for(w.user_exec_a)).process(tid)

    anchor = (
        await session.execute(select(Activity).where(Activity.transcript_id == tid))
    ).scalars().all()
    assert anchor == []
    assert result["follow_up_drafted"] == 0
    skips = set(
        (
            await session.execute(
                select(AuditLog.action).where(AuditLog.org_id == w.org_a.id)
            )
        ).scalars().all()
    )
    assert "transcript.auto_anchor_skipped" in skips


@pytest.mark.asyncio
async def test_ambiguous_deal_skips_anchor_honestly(
    session, seeded_world, actor_for, stub_llm, captured_emails
):
    """Two open deals on the matched account = ambiguous. The Scribe must
    NOT pick one — it skips (audited), leaving the human HITL tag-resolution
    path to disambiguate."""
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    contact = await _contact(session, w.org_a.id, w.account_a1.id)
    await _open_opp(session, actor_for, w, offering, name="Deal-A")
    await _open_opp(session, actor_for, w, offering, name="Deal-B")
    tid = await _ingest_meeting(
        session,
        actor_for(w.user_exec_a),
        participants=[{"email": contact.email, "name": "Dana Buyer"}],
    )
    await TranscriptService(session, actor_for(w.user_exec_a)).process(tid)

    anchor = (
        await session.execute(select(Activity).where(Activity.transcript_id == tid))
    ).scalars().all()
    assert anchor == []
    skips = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.org_id == w.org_a.id,
                AuditLog.action == "transcript.auto_anchor_skipped",
            )
        )
    ).scalars().all()
    assert skips
    # The skip names the ambiguity honestly (candidate opps recorded).
    assert any(
        (s.context or {}).get("reason") == "ambiguous_open_opps" for s in skips
    )
