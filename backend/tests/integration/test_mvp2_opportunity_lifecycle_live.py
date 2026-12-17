
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.integrations.llm.base import LLMResponse
from src.integrations.llm.mock_adapter import MockLLMClient
from src.models.account import Account, AccountStatus
from src.models.contact import Contact
from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.services.action_engine import ActionEngine
from src.services.approval_request_service import ApprovalRequestService
from src.services.mission_control_service import MissionControlService
from src.services.opportunity_service import OpportunityService
from src.services.opportunity_workspace_service import OpportunityWorkspaceService
from src.services.quote_service import QuoteService
from src.services.target_forecast_service import ForecastService
from src.services.transcript_service import TranscriptService

pytestmark = pytest.mark.integration

FY = datetime.now(UTC).year
CUSTOMER_EMAIL = "buyer@mvp2.test"


class _StubLLM(MockLLMClient):
    async def complete(self, *, system, messages, max_tokens=1024, temperature=0.2, tools=None):
        s = system.lower()
        if "action items" in s:
            content = json.dumps({"items": [
                {"description": "Send security doc", "owner_name": "Us",
                 "owner_role": "us", "due_date_iso": None, "evidence_quote": "we'll send"}]})
        elif "knowledge tags" in s:
            content = json.dumps({"tags": []})
        elif "follow-up" in s:
            content = json.dumps({"subject": "Thanks", "body_markdown": "Great meeting."})
        elif "proposal narrative" in s:
            content = json.dumps({"narrative": "Proposal: USD 300,000."})
        elif "summarise" in s:
            content = json.dumps({"summary_markdown": "Pilot discussed; strong intent.",
                                  "key_decisions": ["Proceed to pilot"], "risks": []})
        else:
            content = "{}"
        return LLMResponse(content=content, confidence=0.9, rationale="stub",
                           model="stub-1", provider="mock", input_tokens=10,
                           output_tokens=20, cost_usd=Decimal("0"), latency_ms=1)


@pytest.fixture
def stub_llm(monkeypatch):
    monkeypatch.setattr("src.integrations.llm.get_llm_client", lambda: _StubLLM())


@pytest.mark.asyncio
async def test_workspace_reflects_the_whole_lifecycle(
    session, seeded_world, actor_for, stub_llm, captured_emails
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    system = actor_for(w.user_exec_a)

    off = ServiceOffering(org_id=w.org_a.id, name="M2", code=f"M2-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    contact = Contact(org_id=w.org_a.id, account_id=w.account_a1.id, first_name="Bo",
                     last_name="Buyer", email=CUSTOMER_EMAIL, is_decision_maker=True)
    session.add(contact)
    await session.flush()
    opp = await OpportunityService(session, rep).create(
        name=f"M2-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("300000"),
        probability_pct=50, has_promise=True,
    )

    tsvc = TranscriptService(session, system)
    out = await tsvc.ingest(
        meeting_id=f"m-{uuid.uuid4().hex[:8]}", provider="teams_native",
        recording_url=None, transcript_url=None, occurred_at=None,
        participants=[{"email": CUSTOMER_EMAIL, "name": "Bo Buyer"}],
        consent_captured=True, consent_evidence_ref="ok")
    tid = uuid.UUID(out["transcript_id"])
    t = await tsvc.get(tid)
    t.transcript_text = "Pilot discussed."
    await session.flush()
    await tsvc.process(tid)

    qsvc = QuoteService(session, rep)
    quote = await qsvc.create_draft(opportunity_id=opp.id, amount=Decimal("300000"), currency="USD")
    si = await qsvc.submit_send(quote_id=quote.id, to_contact_id=contact.id)
    await ApprovalRequestService(session, rep).approve(si.approval_request_id)
    await ActionEngine(session, rep).execute_approved(si.id)
    await qsvc.accept(quote_id=quote.id)
    await session.refresh(opp)

    await ActionEngine(session, system).submit(
        intent_type="apply_contract_executed", subject_type="opportunities",
        subject_id=None,
        payload={"contract_id": "CON-M2", "clm_request_id": opp.clm_request_id,
                 "contract_value": "300000", "contract_currency": "USD"},
        actor_kind="agent", actor_agent_id="platform",
        trigger_ref="clm:executed:CON-M2", rationale="executed")
    await session.refresh(opp)
    assert opp.close_outcome == CloseOutcome.WON

    ws = await OpportunityWorkspaceService(session, system).workspace(opp.id)

    kinds = {e["kind"] for e in ws["timeline"]}
    assert {"meeting", "proposal"} <= kinds
    assert "ai_action" in kinds or "milestone" in kinds
    assert all(e["ref"].get("id") and e["ts"] for e in ws["timeline"])

    assert any("pilot" in (m["summary"] or "").lower() for m in ws["memory"]["meetings"])

    assert ws["health"]["score"] == sum(f["points"] for f in ws["health"]["factors"])

    assert ws["buying_committee"]["personas_present"]["decision_maker"] is True

    assert ws["recommendations"]["next_best_action"]["action"]

    assert ws["readiness"]["closed_won"]["ready"] is True

    acct = (await session.execute(
        select(Account.account_status).where(Account.id == w.account_a1.id)
    )).scalar_one()
    assert acct == AccountStatus.ACTIVE_CUSTOMER

    cum = await ForecastService(session, system).cumulative_forecast(FY)
    assert cum["won_to_date"] >= Decimal("300000")

    briefing = await MissionControlService(session, system).briefing()
    assert briefing["blocks"]
    assert timedelta
