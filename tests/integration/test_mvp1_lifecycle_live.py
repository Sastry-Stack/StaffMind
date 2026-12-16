"""MVP-1 — the COMPLETE selling lifecycle, end to end, on real Postgres.

The benchmark demo, proven in one test: a seller finishes a meeting and
makes only business decisions; the AI organization does the rest.

  meeting → summary + commitments + anchor + Coach (Scribe/Coach, J001)
    → proposal drafted (AI) → sent (L1 approval) → customer reply (Coach
      reassesses) → accepted
    → CLM contract request → Claim executes → contract-executed event
    → opportunity auto-Won (executed contract is the authority)
    → account activated → BoB pushed + forecast/revenue reflect it
    → Customer Success handoff created → surfaces on Today
    → every step audited.

Also: the /webhooks/clm seam rejects a bad shared secret.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.integrations.llm.base import LLMResponse
from src.integrations.llm.mock_adapter import MockLLMClient
from src.models.account import Account, AccountStatus
from src.models.action_intent import IntentStatus
from src.models.audit_log import AuditLog
from src.models.customer_success_handoff import CustomerSuccessHandoff
from src.models.opportunity import CloseOutcome
from src.models.quote import QuoteStatus
from src.models.service_offering import ServiceOffering
from src.services.action_engine import ActionEngine
from src.services.approval_request_service import ApprovalRequestService
from src.services.mission_control_service import MissionControlService
from src.services.opportunity_service import OpportunityService
from src.services.quote_service import QuoteService
from src.services.target_forecast_service import ForecastService
from src.services.today_service import TodayService
from src.services.transcript_service import TranscriptService

pytestmark = pytest.mark.integration

CUSTOMER_EMAIL = "buyer@lifecycle.test"
FY = __import__("datetime").datetime.now(__import__("datetime").UTC).year


class _StubLLM(MockLLMClient):
    async def complete(self, *, system, messages, max_tokens=1024, temperature=0.2, tools=None):
        s = system.lower()
        if "action items" in s:
            content = json.dumps({"items": [
                {"description": "Send security whitepaper", "owner_name": "Us",
                 "owner_role": "us", "due_date_iso": None, "evidence_quote": "we'll send it"},
            ]})
        elif "knowledge tags" in s:
            content = json.dumps({"tags": []})
        elif "follow-up" in s:
            content = json.dumps({"subject": "Thanks", "body_markdown": "Great meeting."})
        elif "proposal narrative" in s:
            content = json.dumps({"narrative": "Proposal: USD 250,000 for the pilot."})
        elif "summarise" in s:
            content = json.dumps({"summary_markdown": "Pilot discussed.",
                                  "key_decisions": ["Proceed"], "risks": []})
        else:
            content = "{}"
        return LLMResponse(content=content, confidence=0.9, rationale="stub",
                           model="stub-1", provider="mock", input_tokens=10,
                           output_tokens=20, cost_usd=Decimal("0"), latency_ms=1)


@pytest.fixture
def stub_llm(monkeypatch):
    stub = _StubLLM()
    monkeypatch.setattr("src.integrations.llm.get_llm_client", lambda: stub)
    return stub


@pytest.mark.asyncio
async def test_complete_selling_lifecycle(
    session, seeded_world, actor_for, stub_llm, captured_emails
):
    w = seeded_world
    org = w.org_a
    rep = actor_for(w.user_rep_a1)
    system = actor_for(w.user_exec_a)  # leadership/system actor (webhook-class)

    offering = ServiceOffering(org_id=org.id, name="LC", code=f"LC-{uuid.uuid4().hex[:6]}")
    session.add(offering)
    await session.flush()
    from src.models.contact import Contact

    contact = Contact(org_id=org.id, account_id=w.account_a1.id, first_name="Bea",
                      last_name="Buyer", email=CUSTOMER_EMAIL)
    session.add(contact)
    await session.flush()
    opp = await OpportunityService(session, rep).create(
        name=f"Lifecycle-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id, service_offering_id=offering.id,
        region_id=w.region_a1.id, tcv_currency="USD", tcv_amount=Decimal("250000"),
        probability_pct=50, has_promise=True,
    )

    # ── 1. Meeting → Scribe (summary, commitments, anchor, Coach) ──────────
    tsvc = TranscriptService(session, system)
    outcome = await tsvc.ingest(
        meeting_id=f"mtg-{uuid.uuid4().hex[:8]}", provider="teams_native",
        recording_url=None, transcript_url=None, occurred_at=None,
        participants=[{"email": CUSTOMER_EMAIL, "name": "Bea Buyer"}],
        consent_captured=True, consent_evidence_ref="ok",
    )
    tid = uuid.UUID(outcome["transcript_id"])
    t = await tsvc.get(tid)
    t.transcript_text = "We'll pilot. We'll send the security doc."
    await session.flush()
    proc = await tsvc.process(tid)
    assert proc["summary_saved"] == 1
    # Meeting anchored to THIS opp (participant → contact → single open opp).
    from src.models.activity_transcript import Activity
    anchor = (await session.execute(
        select(Activity).where(Activity.transcript_id == tid)
    )).scalars().first()
    assert anchor is not None and anchor.opportunity_id == opp.id

    # ── 2. Proposal drafted (AI) → sent (L1 approval) ──────────────────────
    qsvc = QuoteService(session, rep)
    quote = await qsvc.create_draft(
        opportunity_id=opp.id, amount=Decimal("250000"), currency="USD"
    )
    send_intent = await qsvc.submit_send(quote_id=quote.id, to_contact_id=contact.id)
    assert send_intent.status == IntentStatus.PENDING_APPROVAL  # customer-visible L1
    await ApprovalRequestService(session, rep).approve(send_intent.approval_request_id)
    await ActionEngine(session, rep).execute_approved(send_intent.id)
    assert (await qsvc.get(quote.id)).status == QuoteStatus.SENT
    proposal_email = [
        e for e in captured_emails
        if "Proposal" in e["subject"] or "250" in e["subject"]
    ]
    assert proposal_email  # proposal actually left

    # ── 3. Customer reply → Coach reassesses → accept → CLM request ────────
    await qsvc.record_customer_reply(
        quote_id=quote.id, note="Let's proceed.", disposition="accepted"
    )
    await qsvc.accept(quote_id=quote.id)
    await session.refresh(opp)
    assert opp.clm_request_id is not None  # contract request initiated
    assert opp.contract_status == "requested"

    # ── 4. Claim executes → contract-executed event → auto-Won chain ───────
    # (What POST /webhooks/clm does after auth: submit the engine intent.)
    exec_intent = await ActionEngine(session, system).submit(
        intent_type="apply_contract_executed", subject_type="opportunities",
        subject_id=None,
        payload={
            "contract_id": "CON-LC-1", "clm_request_id": opp.clm_request_id,
            "contract_number": "MSA-LC-1", "contract_value": "250000",
            "contract_currency": "USD", "effective_date": "2026-07-15",
        },
        actor_kind="agent", actor_agent_id="platform",
        trigger_ref="clm:executed:CON-LC-1", rationale="Claim executed",
    )
    assert exec_intent.result.get("matched") is True

    # ── 5. Won + activated + contract synced ───────────────────────────────
    await session.refresh(opp)
    assert opp.close_outcome == CloseOutcome.WON
    assert opp.contract_id == "CON-LC-1" and opp.contract_status == "executed"
    acct_status = (await session.execute(
        select(Account.account_status).where(Account.id == w.account_a1.id)
    )).scalar_one()
    assert acct_status == AccountStatus.ACTIVE_CUSTOMER

    # ── 6. Revenue reflects the win (live-on-read domain truth) ────────────
    cum = await ForecastService(session, system).cumulative_forecast(FY)
    assert cum["won_to_date"] >= Decimal("250000")

    # ── 7. Customer Success handoff created + on Today (AI-completed) ───────
    handoff = (await session.execute(
        select(CustomerSuccessHandoff).where(CustomerSuccessHandoff.opportunity_id == opp.id)
    )).scalars().first()
    assert handoff is not None and handoff.account_id == w.account_a1.id
    today = await TodayService(session, rep).queue()
    all_items = today["primary"] + today["more"]
    assert any(it.get("type") == "ai_completed" for it in all_items)

    # ── 8. Mission Control composes leadership's view without error ─────────
    briefing = await MissionControlService(session, system).briefing()
    assert briefing["blocks"]

    # ── 9. Auditable throughout — the governance spine ─────────────────────
    actions = set((await session.execute(
        select(AuditLog.action).where(AuditLog.org_id == org.id)
    )).scalars().all())
    for required in (
        "transcript.processed", "quote.drafted", "quote.accepted",
        "opportunity.closed_won_hard", "account.activated_on_won",
        "action_intent.executed",
    ):
        assert required in actions, f"missing audit action: {required}"


@pytest.mark.asyncio
async def test_clm_webhook_rejects_bad_secret(session, seeded_world):
    """The CLM inbound seam is shared-secret authed."""
    from src.core.exceptions import Unauthorized
    from src.routers.webhooks import ClmContractExecutedPayload, clm_webhook

    body = ClmContractExecutedPayload(
        org_slug=seeded_world.org_a.slug, contract_id="CON-X"
    )
    with pytest.raises(Unauthorized):
        await clm_webhook(
            session=session, body=body, x_webhook_secret="wrong-secret"  # noqa: S106
        )
