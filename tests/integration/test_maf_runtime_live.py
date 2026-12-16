"""Real Microsoft Agent Framework runtime — controlled end-to-end validation
(ADR-009 item 3).

Unlike every other agent test (which monkeypatches a deterministic
ScriptedAgentRuntime), these run BOTH agents through the ACTUAL
``MafAgentRuntime`` against real Claude — the path that ships in production.
They prove the governance properties hold on real model output: tool calling
+ args + results flow, citations are validated (never a stray), audit rows are
written, and no write escapes the Action
Engine.

Gated behind ``MAF_LIVE_VALIDATION=1`` (it costs tokens + is non-deterministic
in content) — CI's parity suite uses the scripted runtime; this is the opt-in
real-provider validation. Requires LLM_PROVIDER=claude + ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import os
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models.activity_transcript import ActionItem
from src.models.audit_log import AuditLog
from src.models.staffmind_session import StaffMindMessage
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration

_GATE = os.getenv("MAF_LIVE_VALIDATION") == "1"
_skip = pytest.mark.skipif(
    not _GATE,
    reason="real-MAF validation is opt-in (set MAF_LIVE_VALIDATION=1; needs LLM_PROVIDER=claude).",
)


@pytest.fixture
def real_runtime(monkeypatch):
    """Force the runtime path ON and use the REAL runtime (no monkeypatch)."""
    from src.core import config as core_config

    monkeypatch.setenv("STAFFMIND_RUNTIME_ENABLED", "true")
    core_config.get_settings.cache_clear()
    settings = core_config.get_settings()
    assert settings.LLM_PROVIDER == "claude", "real-MAF validation needs LLM_PROVIDER=claude"
    yield
    core_config.get_settings.cache_clear()


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="MAF", code=f"MAF-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for, offering_a):
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    return await svc.create(
        name=f"MAF-Deal-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("85000"),
    )


@_skip
@pytest.mark.asyncio
async def test_staffmind_runs_on_real_maf_with_governance(
    session, seeded_world, actor_for, real_runtime, opp_a1
):
    from src.services.ask_staffmind_service import AskStaffMindService

    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text=f"tell me about the {opp_a1.name} deal")

    # A real assistant message came back through the runtime path.
    assert isinstance(msg, StaffMindMessage)
    assert msg.role == "assistant"
    assert msg.content
    # This lane exists to prove REAL Claude works — a degraded run (missing /
    # expired key, provider outage) satisfies every governance assertion below
    # trivially without the model ever running, so it MUST fail here, not pass.
    assert msg.tool_trace.get("mode") == "runtime", (
        "real-MAF validation degraded — the model did not run "
        "(check ANTHROPIC_API_KEY / provider); this lane must not green on it."
    )

    # Citations are VALIDATED — every kept cite was real evidence (no stray).
    stripped = set(msg.tool_trace.get("stripped_citations") or [])
    assert not (set(msg.citations) & stripped), "a stray citation survived validation"

    # Audit: the turn wrote a staffmind.turn row.
    rows = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "staffmind.turn")
            .where(AuditLog.entity_id == s.id)
        )
    ).scalars().all()
    assert rows, "the real-runtime turn must write a staffmind.turn audit row"

    # Engine-only: a read turn created no ActionItem directly.
    tasks = (await session.execute(select(ActionItem))).scalars().all()
    assert tasks == [] or all(t.opportunity_id != opp_a1.id for t in tasks), (
        "a read turn must not write domain rows outside the Action Engine"
    )



@_skip
@pytest.mark.asyncio
async def test_analyst_runs_on_real_maf(
    session, seeded_world, actor_for, real_runtime, opp_a1
):
    from src.services.analyst_service import AnalystService

    out = await AnalystService(session, actor_for(seeded_world.user_rep_a1)).analyze(
        "how does my pipeline look and what should I focus on?"
    )
    # Must actually run the real model — a degraded run passes the rest
    # trivially and would hide a broken deploy key (see StaffMind lane).
    assert out["mode"] == "runtime", (
        "real-MAF validation degraded — the model did not run "
        "(check ANTHROPIC_API_KEY / provider); this lane must not green on it."
    )
    assert out["report"]
    assert isinstance(out["citations"], list)
    assert out["prompt_version"] == "analyst.v2"

    rows = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "analyst.analyze")
        )
    ).scalars().all()
    assert rows, "the real-runtime analysis must write an analyst.analyze audit row"

    # Read-only: the Analyst mutated no domain state.
    tasks = (await session.execute(select(ActionItem))).scalars().all()
    assert all(t.opportunity_id != opp_a1.id for t in tasks)
