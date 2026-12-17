
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from src.core.exceptions import NotFound, PermissionDenied
from src.models.account import AccountStatus
from src.models.activity_transcript import (
    ActionItem,
    ActionItemStatus,
    Activity,
    ActivityType,
    MeetingTranscript,
    RecordingProvider,
    TranscriptProcessed,
)
from src.models.audit_log import AuditLog
from src.models.contact import Contact
from src.models.customer_success_handoff import CsHandoffStatus, CustomerSuccessHandoff
from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.services.customer_workspace_service import CustomerWorkspaceService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _seed_customer(session, w, rep):
    off = ServiceOffering(org_id=w.org_a.id, name="CS", code=f"CS-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    won = await OpportunityService(session, rep).create(
        name=f"Won-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("500000"), probability_pct=100,
    )
    won.close_outcome = CloseOutcome.WON
    won.contract_status = "executed"
    won.contract_id = "CLM-123"
    won.contract_number = "C-000123"
    won.contract_value = Decimal("500000")
    won.contract_currency = "USD"
    won.contract_effective_date = date.today() - timedelta(days=320)
    won.contract_expiration_date = date.today() + timedelta(days=45)
    won.contract_renewal_date = date.today() + timedelta(days=45)

    expansion = await OpportunityService(session, rep).create(
        name=f"Expand-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("200000"), probability_pct=40,
    )

    w.account_a1.account_status = AccountStatus.ACTIVE_CUSTOMER

    session.add(CustomerSuccessHandoff(
        org_id=w.org_a.id, opportunity_id=won.id, account_id=w.account_a1.id,
        from_owner_user_id=w.user_rep_a1.id, status=CsHandoffStatus.PENDING,
        summary="Kickoff scheduled; success criteria captured.", evidence_refs=[],
    ))

    dm = Contact(org_id=w.org_a.id, account_id=w.account_a1.id, first_name="Deb",
                 last_name="Maker", email=f"deb-{uuid.uuid4().hex[:5]}@c.test",
                 is_decision_maker=True)
    session.add(dm)
    await session.flush()

    now = datetime.now(UTC)
    tx = MeetingTranscript(
        org_id=w.org_a.id, provider=RecordingProvider.MANUAL_UPLOAD,
        recorded_at=now - timedelta(days=2), participants={"names": ["Deb"]},
        transcript_text="Quarterly review. Renewal on track.",
        processed_status=TranscriptProcessed.PROCESSED,
        summary_json={"summary_markdown": "QBR: healthy adoption, renewal discussion opened.",
                      "key_decisions": ["Expand to a second team"]},
    )
    session.add(tx)
    await session.flush()
    session.add_all([
        Activity(org_id=w.org_a.id, activity_type=ActivityType.MEETING,
                 subject="QBR", occurred_at=now - timedelta(days=2),
                 opportunity_id=won.id, contact_id=dm.id, transcript_id=tx.id,
                 extracted_by_agent=True),
        Activity(org_id=w.org_a.id, activity_type=ActivityType.EMAIL,
                 subject="Account check-in", occurred_at=now - timedelta(days=5),
                 account_id=w.account_a1.id, contact_id=dm.id),
    ])
    session.add(ActionItem(
        org_id=w.org_a.id, opportunity_id=won.id, owner_user_id=w.user_rep_a1.id,
        description="Deliver integration runbook", due_date=date.today() - timedelta(days=3),
        status=ActionItemStatus.OPEN,
    ))
    session.add(AuditLog(
        org_id=w.org_a.id, user_id=w.user_rep_a1.id, action="account.activated_on_won",
        entity_type="opportunities", entity_id=won.id, context={},
    ))
    await session.flush()
    return won, expansion


@pytest.mark.asyncio
async def test_customer_workspace_composes_all_sections(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    won, expansion = await _seed_customer(session, w, rep)

    ws = await CustomerWorkspaceService(session, rep).workspace(w.account_a1.id)

    assert ws["customer"]["account_status"] == "active_customer"

    assert ws["contract_status"]["status"] == "executed"
    assert ws["contract_status"]["days_to_renewal"] is not None

    assert ws["onboarding"]["handoff_created"] is True
    assert ws["onboarding"]["overdue_commitments"] >= 1

    assert 0 <= ws["health"]["score"] <= 100
    assert ws["health"]["score"] == sum(f["points"] for f in ws["health"]["factors"])
    assert ws["health"]["band"] in ("healthy", "watch", "at_risk")
    assert all(f.get("evidence") for f in ws["health"]["factors"])

    assert ws["renewal"]["in_window"] is True
    assert ws["renewal"]["blockers"]
    assert "probability" not in ws["renewal"]

    codes = {s["code"] for s in ws["expansion"]}
    assert "active_expansion_pipeline" in codes

    nba = ws["recommendations"]["next_best_action"]
    assert nba["action"]
    assert nba["source"] in ("renewal", "expansion", "health", "cadence")

    tl = ws["timeline"]
    assert len(tl) >= 2
    ts_list = [e["ts"] for e in tl]
    assert ts_list == sorted(ts_list, reverse=True)
    assert all(e["ref"].get("id") for e in tl)
    assert "milestone" in {e["kind"] for e in tl}

    assert len(ws["memory"]["meetings"]) >= 1

    assert any(c["overdue"] for c in ws["open_commitments"])


@pytest.mark.asyncio
async def test_customer_memory_read(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    await _seed_customer(session, w, rep)
    mem = await CustomerWorkspaceService(session, rep).memory(w.account_a1.id)
    assert len(mem["meetings"]) >= 1
    assert "note" in mem


@pytest.mark.asyncio
async def test_portfolio_and_briefing_leadership_only(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    await _seed_customer(session, w, rep)

    exec_actor = actor_for(w.user_exec_a)
    p = await CustomerWorkspaceService(session, exec_actor).portfolio()
    names_renewal = {r["name"] for r in p["renewals_in_window"]}
    names_expand = {e["name"] for e in p["expansion_opportunities"]}
    assert "A1 Inc" in names_renewal
    assert "A1 Inc" in names_expand

    briefing = await CustomerWorkspaceService(session, exec_actor).briefing()
    assert briefing["summary"]
    assert briefing["leadership_agenda"]

    with pytest.raises(PermissionDenied):
        await CustomerWorkspaceService(session, rep).portfolio()


@pytest.mark.asyncio
async def test_staffmind_today_and_mission_control_surface_the_customer(
    session, seeded_world, actor_for
):
    from src.services.ask_staffmind_service import AskStaffMindService
    from src.services.mission_control_service import MissionControlService
    from src.services.today_service import TodayService

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    await _seed_customer(session, w, rep)

    from src.services.agent_read_tools import AgentReadTools

    tools = AgentReadTools(session, rep)
    rows = await tools._tool_customer_workspace({"name": "A1"})
    assert rows and all(r.get("cite") for r in rows)
    assert any("health" in r["label"].lower() for r in rows)
    refused = await tools._tool_customer_briefing({})
    assert refused[0]["label"] == "Leadership only"
    exec_tools = AgentReadTools(session, actor_for(w.user_exec_a))
    exec_rows = await exec_tools._tool_customer_briefing({})
    assert any(r["label"] == "Customer briefing" for r in exec_rows)

    q = await TodayService(session, rep).queue()
    fps = {i["fingerprint"] for i in (q["primary"] + q["more"])}
    assert any(fp.startswith("customer_renewal:") for fp in fps)

    mc = await MissionControlService(session, actor_for(w.user_exec_a)).briefing()
    ca = mc["blocks"]["customer_attention"]
    assert "A1 Inc" in {r["name"] for r in ca["renewals_in_window"]}


@pytest.mark.asyncio
async def test_workspace_404_for_cross_region_actor(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    await _seed_customer(session, w, rep)
    with pytest.raises(NotFound):
        await CustomerWorkspaceService(
            session, actor_for(w.user_pre_sales_a1)).workspace(w.account_a2.id)
