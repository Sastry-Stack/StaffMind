
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.agents.runtime.mock_runtime import FinalStep, ScriptedAgentRuntime, ToolStep
from src.models.activity_transcript import ActionItem
from src.models.audit_log import AuditLog
from src.models.staffmind_session import StaffMindMessage
from src.services import ask_staffmind_service as acs
from src.services.ask_staffmind_service import AskStaffMindService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
def runtime_on(monkeypatch):
    from src.core import config as core_config

    monkeypatch.setenv("STAFFMIND_RUNTIME_ENABLED", "true")
    core_config.get_settings.cache_clear()
    yield
    core_config.get_settings.cache_clear()


def _use_script(monkeypatch, script):
    import src.agents.runtime as rt

    monkeypatch.setattr(rt, "get_agent_runtime", lambda: ScriptedAgentRuntime(script))


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="StaffMind-RT", code=f"CRT-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for, offering_a):
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    return await svc.create(
        name=f"StaffMindRT-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("75000"),
    )


@pytest.mark.asyncio
async def test_runtime_turn_returns_same_message_shape(
    session, seeded_world, actor_for, runtime_on, monkeypatch, opp_a1
):
    _use_script(monkeypatch, [
        ToolStep("opportunity_lookup", {"name": opp_a1.name}),
        FinalStep(
            f"Found **{opp_a1.name}**.\n"
            f"<<<CITES: opportunity:{opp_a1.id}>>>\n"
            "<<<NEXT: review the stale deal>>>"
        ),
    ])
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text=f"look up {opp_a1.name}")

    assert isinstance(msg, StaffMindMessage)
    assert msg.role == "assistant"
    assert msg.content
    assert msg.citations == [f"opportunity:{opp_a1.id}"]
    assert msg.tool_trace["mode"] == "runtime"
    assert msg.tool_trace["prompt_version"] == acs._RUNTIME_PROMPT_VERSION
    assert "opportunity_lookup" in msg.tool_trace["tools"]
    assert "**Suggested next:** review the stale deal" in msg.content


@pytest.mark.asyncio
async def test_runtime_strips_uncited_evidence(
    session, seeded_world, actor_for, runtime_on, monkeypatch, opp_a1
):
    _use_script(monkeypatch, [
        ToolStep("opportunity_lookup", {"name": opp_a1.name}),
        FinalStep(
            f"Details on the deal.\n<<<CITES: opportunity:{opp_a1.id}, made:up:999>>>"
        ),
    ])
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text=f"tell me about {opp_a1.name}")

    assert f"opportunity:{opp_a1.id}" in msg.citations
    assert "made:up:999" not in msg.citations
    assert "made:up:999" in (msg.tool_trace.get("stripped_citations") or [])


@pytest.mark.asyncio
async def test_runtime_honest_empty_when_all_tools_empty(
    session, seeded_world, actor_for, runtime_on, monkeypatch
):
    _use_script(monkeypatch, [
        ToolStep("leads_query", {"question": "how many leads do I have?"}),
        FinalStep("You have 5 deals worth $1M.\n<<<CITES: opp:fabricated>>>"),
    ])
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a2))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text="how many deals do I have?")

    assert "nothing to report" in msg.content.lower()
    assert msg.citations == []
    assert "$1M" not in msg.content


@pytest.mark.asyncio
async def test_turn_refused_when_org_ai_budget_exhausted(
    session, seeded_world, actor_for, runtime_on, monkeypatch
):
    from src.core.exceptions import BudgetExceeded

    seeded_world.org_a.ai_spent_usd = seeded_world.org_a.ai_budget_usd
    await session.flush()

    _use_script(monkeypatch, [FinalStep("should never run")])
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    with pytest.raises(BudgetExceeded):
        await svc.turn(s.id, user_text="what should I focus on?")


@pytest.mark.asyncio
async def test_runtime_zero_tool_answer_degrades_to_clarify(
    session, seeded_world, actor_for, runtime_on, monkeypatch
):
    _use_script(monkeypatch, [
        FinalStep("You have 12 open deals worth $4.2M closing this quarter."),
    ])
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text="how's my quarter looking?")

    assert msg.tool_trace["mode"] == "clarify"
    assert msg.citations == []
    assert "$4.2M" not in msg.content
    assert "your own" in msg.content.lower()


@pytest.mark.asyncio
async def test_runtime_refusal_row_id_is_not_citable(
    session, seeded_world, actor_for, runtime_on, monkeypatch
):
    _use_script(monkeypatch, [
        ToolStep("revenue_review", {}),
        FinalStep(
            "The book is pacing ahead of plan.\n"
            "<<<CITES: revenue_review:leadership_only>>>"
        ),
    ])
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text="how is the whole book doing?")

    assert msg.citations == []
    assert "revenue_review:leadership_only" in (
        msg.tool_trace.get("stripped_citations") or []
    )


@pytest.mark.asyncio
async def test_runtime_degrades_honestly_on_provider_failure(
    session, seeded_world, actor_for, runtime_on, monkeypatch
):
    import src.agents.runtime as rt
    from src.core.exceptions import DegradedMode

    class Boom:
        async def run(self, **kwargs):
            raise DegradedMode("provider unreachable")

    monkeypatch.setattr(rt, "get_agent_runtime", lambda: Boom())
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text="what should I focus on?")

    assert msg.tool_trace["mode"] == "degraded"
    assert msg.citations == []
    assert msg.proposed_action is None
    assert "temporarily unavailable" in msg.content.lower()


@pytest.mark.asyncio
async def test_runtime_leadership_tool_refuses_rep_without_leaking(
    session, seeded_world, actor_for, runtime_on, monkeypatch
):
    _use_script(monkeypatch, [
        ToolStep("revenue_briefing", {"fiscal_year": 2026}),
        FinalStep("Here is the CRO briefing...\n<<<CITES: rev:1>>>"),
    ])
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text="show me the revenue briefing")

    assert msg.citations == []
    assert "revenue_briefing" in msg.tool_trace["tools"]


@pytest.mark.asyncio
async def test_runtime_proposes_task_via_engine_only(
    session, seeded_world, actor_for, runtime_on, monkeypatch, opp_a1
):
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    s.anchors = {"opportunity": str(opp_a1.id)}
    await session.flush()

    _use_script(monkeypatch, [
        ToolStep(
            "propose_create_task",
            {"title": "Send pricing", "opportunity_id": str(opp_a1.id)},
        ),
        FinalStep("I've prepared a task for your approval."),
    ])
    msg = await svc.turn(s.id, user_text="remind me to send pricing")

    assert msg.proposed_action is not None
    assert msg.proposed_action["action"] == "create_task"
    tasks = (await session.execute(select(ActionItem))).scalars().all()
    assert all(t.description != "Send pricing" for t in tasks)

    await svc.confirm_action(msg.id)
    tasks_after = (await session.execute(select(ActionItem))).scalars().all()
    assert any(t.description == "Send pricing" for t in tasks_after)


@pytest.mark.asyncio
async def test_runtime_turn_writes_audit_row(
    session, seeded_world, actor_for, runtime_on, monkeypatch
):
    _use_script(monkeypatch, [ToolStep("my_focus", {}), FinalStep("Focus set.")])
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    await svc.turn(s.id, user_text="focus?")

    rows = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action == "staffmind.turn")
            .where(AuditLog.entity_id == s.id)
        )
    ).scalars().all()
    assert rows, "runtime turn must write a staffmind.turn audit row"
    assert rows[-1].context.get("mode") == "runtime"
