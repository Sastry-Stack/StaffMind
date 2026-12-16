"""Analyst Agent on the governed AgentRuntime (ADR-009) — live tests.

The Analyst is the READ-ONLY researcher of the 2-agent model. These prove,
on real Postgres with a deterministic scripted runtime standing in for the
model (the tool HANDLERS run for real — scoping, citation validation,
honest-empty, audit are all real):

  * a successful analysis parses into a cited report;
  * the tool surface is READ-ONLY (no governed-write/propose tools exist);
  * uncited claims are stripped;
  * all-empty evidence → honest "nothing to report" (never fabricated);
  * a provider/runtime failure degrades honestly;
  * a leadership-gated tool refuses a rep without leaking;
  * every run writes an analyst.analyze audit row;
  * no business-state mutation occurs (read-only, L0).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.agents.runtime.mock_runtime import FinalStep, ScriptedAgentRuntime, ToolStep
from src.models.audit_log import AuditLog
from src.models.staffmind_session import StaffMindSession
from src.services.analyst_service import AnalystService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


def _use_script(monkeypatch, script):
    import src.agents.runtime as rt

    monkeypatch.setattr(rt, "get_agent_runtime", lambda: ScriptedAgentRuntime(script))


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Analyst", code=f"AN-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for, offering_a):
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    return await svc.create(
        name=f"Analyst-Deal-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("90000"),
    )


# ── Successful analysis → cited report ──────────────────────────────────────

@pytest.mark.asyncio
async def test_analyze_returns_cited_report(
    session, seeded_world, actor_for, monkeypatch, opp_a1
):
    _use_script(monkeypatch, [
        ToolStep("opportunity_lookup", {"name": opp_a1.name}),
        FinalStep(
            "## Executive summary\nOne open deal in region.\n"
            "## Findings\n- Deal is active.\n"
            "## Recommendations\n- Keep momentum.\n"
            f"<<<CITES: opportunity:{opp_a1.id}>>>\n"
            "<<<NEXT: review the close plan>>>"
        ),
    ])
    out = await AnalystService(session, actor_for(seeded_world.user_rep_a1)).analyze(
        "how does my pipeline look?"
    )

    assert out["mode"] == "runtime"
    assert out["prompt_version"] == "analyst.v2"
    assert "## Executive summary" in out["report"]
    assert out["citations"] == [f"opportunity:{opp_a1.id}"]
    assert "opportunity_lookup" in out["tools_used"]
    assert "**Suggested next:** review the close plan" in out["report"]


# ── Read-only: no governed-write tools exist on the Analyst surface ─────────

@pytest.mark.asyncio
async def test_analyst_tool_surface_is_read_only(
    session, seeded_world, actor_for
):
    from src.agents.tools import StaffMindTurnAccumulator, build_read_only_runtime_tools
    from src.services.ask_staffmind_service import AskStaffMindService

    host = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    anchor = StaffMindSession(
        org_id=seeded_world.org_a.id, user_id=seeded_world.user_rep_a1.id, title="t"
    )
    tools = build_read_only_runtime_tools(host, anchor, StaffMindTurnAccumulator())
    assert tools, "analyst must have read tools"
    assert all(not t.governed_write for t in tools), (
        "the Analyst surface must expose NO governed-write tools (L0, read-only)"
    )
    names = {t.name for t in tools}
    assert "propose_create_task" not in names
    assert "propose_follow_up" not in names


# ── Citation stripping ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_analyze_strips_uncited_claims(
    session, seeded_world, actor_for, monkeypatch, opp_a1
):
    _use_script(monkeypatch, [
        ToolStep("opportunity_lookup", {"name": opp_a1.name}),
        FinalStep(
            "## Executive summary\nAnalysis.\n## Findings\n- x\n"
            "## Recommendations\n- y\n"
            f"<<<CITES: opportunity:{opp_a1.id}, made:up:1>>>"
        ),
    ])
    out = await AnalystService(session, actor_for(seeded_world.user_rep_a1)).analyze(
        "analyse the deal"
    )
    assert f"opportunity:{opp_a1.id}" in out["citations"]
    assert "made:up:1" not in out["citations"]


# ── Honest-empty: all tools empty → nothing to report ───────────────────────

@pytest.mark.asyncio
async def test_analyze_honest_empty_when_no_evidence(
    session, seeded_world, actor_for, monkeypatch
):
    # opportunity_lookup on a non-matching name returns no rows → honest-empty.
    _use_script(monkeypatch, [
        ToolStep("opportunity_lookup", {"name": "no-such-deal-xyz"}),
        FinalStep("## Executive summary\nRevenue is up 40%.\n<<<CITES: fake:1>>>"),
    ])
    out = await AnalystService(session, actor_for(seeded_world.user_rep_a2)).analyze(
        "how is revenue trending?"
    )
    assert out["citations"] == []
    assert "up 40%" not in out["report"]
    assert "nothing to report" in out["report"].lower()


@pytest.mark.asyncio
async def test_analyze_refused_when_org_ai_budget_exhausted(
    session, seeded_world, actor_for, monkeypatch
):
    """The Analyst's deep run is the app's most expensive AI call — it must
    respect the shared org AI budget. Exhausted budget → refused (402) before
    any LLM work."""
    from src.core.exceptions import BudgetExceeded

    seeded_world.org_a.ai_spent_usd = seeded_world.org_a.ai_budget_usd
    await session.flush()

    _use_script(monkeypatch, [FinalStep("should never run")])
    with pytest.raises(BudgetExceeded):
        await AnalystService(session, actor_for(seeded_world.user_rep_a1)).analyze(
            "deep dive on the book"
        )


@pytest.mark.asyncio
async def test_analyze_zero_tool_report_degrades_to_no_evidence(
    session, seeded_world, actor_for, monkeypatch
):
    """The researcher must ground its findings in what the tools returned. A
    run that called NO tool has no evidence — ungrounded model prose is
    replaced by the honest no-evidence report, never presented as findings
    (the Analyst's copy of the HIGH-1 grounding hole)."""
    _use_script(monkeypatch, [
        # No ToolStep — the model just fabricates a report.
        FinalStep("## Executive summary\nRevenue grew 40% YoY to $12M.\n<<<CITES: x:1>>>"),
    ])
    out = await AnalystService(session, actor_for(seeded_world.user_rep_a2)).analyze(
        "how is revenue trending?"
    )
    assert out["citations"] == []
    assert "40%" not in out["report"] and "$12M" not in out["report"]
    assert "nothing to report" in out["report"].lower()


# ── Provider/runtime failure degrades honestly ──────────────────────────────

@pytest.mark.asyncio
async def test_analyze_degrades_on_provider_failure(
    session, seeded_world, actor_for, monkeypatch
):
    import src.agents.runtime as rt
    from src.core.exceptions import DegradedMode

    class Boom:
        async def run(self, **kwargs):
            raise DegradedMode("provider down")

    monkeypatch.setattr(rt, "get_agent_runtime", lambda: Boom())
    out = await AnalystService(session, actor_for(seeded_world.user_rep_a1)).analyze(
        "deep dive on the book"
    )
    assert out["mode"] == "degraded"
    assert out["citations"] == []
    assert "temporarily unavailable" in out["report"].lower()


# ── Leadership-gated tool refuses a rep without leaking ─────────────────────

@pytest.mark.asyncio
async def test_analyze_leadership_tool_refuses_rep(
    session, seeded_world, actor_for, monkeypatch
):
    _use_script(monkeypatch, [
        ToolStep("revenue_briefing", {"fiscal_year": 2026}),  # leadership-only
        FinalStep(
            "## Executive summary\nThe CRO commit is $9.9M.\n"
            "## Findings\n- x\n## Recommendations\n- y\n"
            "<<<CITES: briefing:2026>>>"
        ),
    ])
    out = await AnalystService(session, actor_for(seeded_world.user_rep_a1)).analyze(
        "give me the revenue briefing"
    )
    # The fabricated leadership cite is stripped (the tool returned only an
    # honest 'leadership only' row, never briefing:2026).
    assert "briefing:2026" not in out["citations"]
    assert "revenue_briefing" in out["tools_used"]


# ── Audit + no business mutation ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_analyze_writes_audit_and_mutates_nothing(
    session, seeded_world, actor_for, monkeypatch, opp_a1
):
    before = (
        await session.execute(select(func.count()).select_from(StaffMindSession))
    ).scalar_one()

    _use_script(monkeypatch, [
        ToolStep("opportunity_lookup", {"name": opp_a1.name}),
        FinalStep(
            "## Executive summary\nok\n## Findings\n- a\n## Recommendations\n- b\n"
            f"<<<CITES: opportunity:{opp_a1.id}>>>"
        ),
    ])
    await AnalystService(session, actor_for(seeded_world.user_rep_a1)).analyze("look")

    rows = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "analyst.analyze")
        )
    ).scalars().all()
    assert rows, "the Analyst must write an analyst.analyze audit row"
    assert rows[-1].context.get("mode") == "runtime"

    # The transient anchor session is NEVER persisted (read-only research is
    # not a conversation).
    after = (
        await session.execute(select(func.count()).select_from(StaffMindSession))
    ).scalar_one()
    assert after == before, "the Analyst must not persist a StaffMindSession row"
