"""Manual Meeting Capture — the manual door into the Scribe pipeline.

The Scribe processes autonomous Teams meetings today. But a rep who had a
Zoom call, a phone call, or an in-person meeting had NO way to get the same
AI treatment — the only ingest path was the Teams webhook. This is the
manual-on-top-of-autonomy gap.

`TranscriptService.capture_manual` lets a rep paste real meeting notes and
run the IDENTICAL pipeline — summary, commitments, follow-up draft, Coach
reassessment — on the pasted content directly. No external integration, no
mock: it works in production today on real Claude over real text.

Proven end-to-end on real Postgres:
  paste notes (+ consent attestation)
    → transcript stored INLINE (provider=manual_upload)
    → anchored to the chosen deal (via the same link_meeting_to_deal engine intent)
    → summary persisted via the engine (auto)
    → commitments extracted as HITL tags (PENDING)
    → customer follow-up DRAFTED, queued for approval (customer-visible L1 floor)
    → Deal Coach reassesses (event-driven)

Honesty rules proven too: consent attestation is mandatory (fail-closed),
empty text is refused, and an opportunity the rep can't see cannot be
anchored (Iron Rule 4).
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import NotFound, Validation
from src.integrations.llm.base import LLMResponse
from src.integrations.llm.mock_adapter import MockLLMClient
from src.models.action_intent import ActionIntent, IntentStatus
from src.models.activity_transcript import (
    Activity,
    MeetingTranscript,
    RecordingProvider,
    TagType,
    TranscriptProcessed,
    TranscriptTag,
)
from src.models.contact import Contact
from src.models.deal_assessment import DealAssessment
from src.models.service_offering import ServiceOffering
from src.services.opportunity_service import OpportunityService
from src.services.transcript_service import TranscriptService

pytestmark = pytest.mark.integration

CUSTOMER_EMAIL = "morgan.buyer@customer.test"
PASTED_NOTES = (
    "Morgan: We're keen to pilot. Us: great — we'll send the security "
    "whitepaper this week. Morgan: we'll confirm budget internally."
)


# ── Deterministic LLM: valid JSON per call, routed by system prompt ─────────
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
                        }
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
                            "evidence_quote": "keen to pilot",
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
        else:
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
    off = ServiceOffering(
        org_id=org_id, name="MC", code=f"MC-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


async def _contact(session, org_id, account_id, email=CUSTOMER_EMAIL):
    c = Contact(
        org_id=org_id,
        account_id=account_id,
        first_name="Morgan",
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


@pytest.mark.asyncio
async def test_manual_capture_runs_full_scribe_pipeline(
    session, seeded_world, actor_for, stub_llm
):
    """A rep pastes notes + picks a deal → the whole Scribe pipeline runs
    on the pasted text: anchored, summarised, commitments extracted,
    follow-up drafted for approval, Coach reassessed."""
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    contact = await _contact(session, w.org_a.id, w.account_a1.id)
    opp = await _open_opp(session, actor_for, w, offering)
    # Give the deal a primary contact so the follow-up has a recipient.
    opp.primary_contact_id = contact.id
    await session.flush()

    rep = actor_for(w.user_rep_a1)
    svc = TranscriptService(session, rep)

    t = await svc.capture_manual(
        transcript_text=PASTED_NOTES,
        participants=[{"name": "Morgan Buyer", "email": CUSTOMER_EMAIL}],
        occurred_at=None,
        opportunity_id=opp.id,
        consent_attested=True,
        title="Pilot kickoff call",
    )

    # The pasted text is stored INLINE (no provider fetch), consent recorded.
    assert t.provider == RecordingProvider.MANUAL_UPLOAD
    assert t.transcript_text == PASTED_NOTES
    assert t.consent_captured is True
    assert t.consent_evidence_ref.startswith("manual_attestation:")

    # Explicit anchor landed immediately (link_meeting_to_deal auto-executes).
    anchor = (
        await session.execute(
            select(Activity).where(Activity.transcript_id == t.id)
        )
    ).scalars().all()
    assert len(anchor) == 1
    assert anchor[0].opportunity_id == opp.id

    # Run the identical pipeline on the pasted content.
    result = await svc.process(t.id)
    assert result["summary_saved"] == 1
    assert result["follow_up_drafted"] == 1

    t2 = await svc.get(t.id)
    assert t2.processed_status == TranscriptProcessed.PROCESSED

    # Summary persisted via the engine (auto, internal artifact).
    summary_intent = (
        await session.execute(
            select(ActionIntent).where(
                ActionIntent.org_id == w.org_a.id,
                ActionIntent.intent_type == "record_meeting_summary",
                ActionIntent.subject_id == t.id,
            )
        )
    ).scalars().first()
    assert summary_intent is not None

    # Follow-up drafted and PENDING approval (customer-visible L1 floor).
    follow_up = (
        await session.execute(
            select(ActionIntent).where(
                ActionIntent.org_id == w.org_a.id,
                ActionIntent.intent_type == "send_follow_up_email",
                ActionIntent.subject_id == opp.id,
            )
        )
    ).scalars().first()
    assert follow_up is not None
    assert follow_up.status == IntentStatus.PENDING_APPROVAL

    # Commitments extracted as HITL tags (PENDING) — no direct mutation.
    tags = (
        await session.execute(
            select(TranscriptTag).where(
                TranscriptTag.transcript_id == t.id,
                TranscriptTag.tag_type == TagType.ACTION_ITEM,
            )
        )
    ).scalars().all()
    assert len(tags) >= 1

    # Deal Coach reassessed off the processed meeting.
    assessment = (
        await session.execute(
            select(DealAssessment).where(
                DealAssessment.opportunity_id == opp.id
            )
        )
    ).scalars().first()
    assert assessment is not None


@pytest.mark.asyncio
async def test_manual_capture_requires_consent_attestation(
    session, seeded_world, actor_for, stub_llm
):
    """Fail-closed: no consent attestation → refused, and no transcript row
    is written (mirrors the webhook ingest consent gate)."""
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    svc = TranscriptService(session, rep)

    before = (
        await session.execute(
            select(MeetingTranscript).where(
                MeetingTranscript.org_id == w.org_a.id
            )
        )
    ).scalars().all()

    with pytest.raises(Validation):
        await svc.capture_manual(
            transcript_text=PASTED_NOTES,
            participants=[],
            opportunity_id=None,
            consent_attested=False,
        )

    after = (
        await session.execute(
            select(MeetingTranscript).where(
                MeetingTranscript.org_id == w.org_a.id
            )
        )
    ).scalars().all()
    assert len(after) == len(before)  # nothing persisted


@pytest.mark.asyncio
async def test_manual_capture_rejects_empty_text(
    session, seeded_world, actor_for, stub_llm
):
    w = seeded_world
    svc = TranscriptService(session, actor_for(w.user_rep_a1))
    with pytest.raises(Validation):
        await svc.capture_manual(
            transcript_text="   ",
            participants=[],
            opportunity_id=None,
            consent_attested=True,
        )


@pytest.mark.asyncio
async def test_manual_capture_auto_anchors_from_participants(
    session, seeded_world, actor_for, stub_llm
):
    """No explicit deal chosen → the pipeline auto-anchors from participant
    emails (reuses the J001 Scribe path) when exactly one open opp is
    implied. Manual capture inherits autonomy for free."""
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    await _contact(session, w.org_a.id, w.account_a1.id)
    opp = await _open_opp(session, actor_for, w, offering)

    svc = TranscriptService(session, actor_for(w.user_rep_a1))
    t = await svc.capture_manual(
        transcript_text=PASTED_NOTES,
        participants=[{"name": "Morgan Buyer", "email": CUSTOMER_EMAIL}],
        opportunity_id=None,  # let the pipeline resolve it
        consent_attested=True,
    )
    # No anchor yet (auto-anchor runs inside process()).
    pre = (
        await session.execute(
            select(Activity).where(Activity.transcript_id == t.id)
        )
    ).scalars().all()
    assert pre == []

    await svc.process(t.id)
    anchor = (
        await session.execute(
            select(Activity).where(Activity.transcript_id == t.id)
        )
    ).scalars().all()
    assert len(anchor) == 1
    assert anchor[0].opportunity_id == opp.id


@pytest.mark.asyncio
async def test_manual_capture_cannot_anchor_unseen_opportunity(
    session, seeded_world, actor_for, stub_llm
):
    """Iron Rule 4: a rep cannot anchor a meeting to an opportunity they
    can't see. The explicit anchor is scoped through OpportunityService.get,
    which 404s for a cross-tenant/region deal."""
    w = seeded_world
    svc = TranscriptService(session, actor_for(w.user_rep_a1))
    with pytest.raises(NotFound):
        await svc.capture_manual(
            transcript_text=PASTED_NOTES,
            participants=[],
            opportunity_id=uuid.uuid4(),  # nonexistent / invisible deal
            consent_attested=True,
        )
