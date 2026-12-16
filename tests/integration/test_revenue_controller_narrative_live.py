"""Live-Postgres tests — the Revenue Controller's NARRATIVE path.

Found by the 2026-07-26 agent audit: all four `revenue_controller.review`
decisions in the development database carried `stop_reason=max_tokens` and
identical deterministic-fallback text. The CRO's "executive read" had never
once been real.

Cause was two bugs stacked:
  1. `max_tokens=500` — too small for a whole-book read, so Claude was cut
     off mid-sentence every time;
  2. the reply was demanded as JSON (`{"read_markdown": ...}`), so a cut-off
     reply lost the closing brace, failed to parse, and silently degraded to
     boilerplate — indistinguishable from a genuine narration.

The fix is markdown-direct (a truncated markdown read is still a usable read)
plus honest truncation reporting. These tests pin all three behaviours.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.integrations.llm.base import LLMResponse
from src.models.agent_decision import AgentDecision

pytestmark = pytest.mark.integration


def _resp(content: str, *, stop_reason: str = "end_turn") -> LLMResponse:
    return LLMResponse(
        content=content,
        confidence=0.5,
        rationale=f"stub stop_reason={stop_reason}.",
        model="stub-1",
        provider="stub",
        input_tokens=10,
        output_tokens=10,
        cost_usd=Decimal("0.0"),
        latency_ms=1,
        stop_reason=stop_reason,
    )


class _StubLLM:
    def __init__(self, resp: LLMResponse) -> None:
        self._resp = resp
        self.max_tokens_seen: int | None = None
        self.system_seen: str = ""

    async def complete(self, *, system, messages, max_tokens=1024, temperature=0.2,
                       tools=None):
        self.max_tokens_seen = max_tokens
        self.system_seen = system
        return self._resp

    async def embed(self, *, text: str):
        return [0.0]


@pytest.fixture
def controller(session, seeded_world, actor_for):
    from src.services.revenue_controller_service import RevenueControllerService

    return RevenueControllerService(session, actor_for(seeded_world.user_exec_a))


async def _narrate(svc, stub, monkeypatch):
    """Drive just the narration step with a stubbed model."""
    monkeypatch.setattr(
        "src.integrations.llm.get_llm_client", lambda: stub, raising=False
    )
    metrics = {
        "fiscal_year": 2026, "target": 1_600_000.0, "won_to_date": 1_530_000.0,
        "weighted_pipeline": 2_838_765.0, "elapsed_fraction": 0.55,
        "gap_to_target": 70_000.0, "coverage": 40.5, "open_deals": [],
        "base_currency": "USD", "fx_indicative": False,
    }
    insights = [{
        "code": "concentration_risk", "severity": "warning",
        "evidence": ["top 3 deals carry 61% of weighted pipeline"],
        "coaching": {
            "impact": "plan depends on a handful of deals",
            "action": "protect the top three",
            "expected_outcome": "coverage spread widens",
            "priority": 1,
        },
    }]
    return await svc._narrate(2026, metrics, insights)


@pytest.mark.asyncio
async def test_long_markdown_read_survives_and_is_not_replaced_by_boilerplate(
    session, controller, monkeypatch
):
    """A real executive read must reach the database intact."""
    real_read = (
        "## FY2026 — ahead of plan, but concentrated\n\n"
        "Booked $1,530,000 against a $1,600,000 target with 55% of the year "
        "elapsed. That is genuinely ahead of pace.\n\n"
        "**The one thing that threatens plan:** the gap is only $70,000, but "
        "weighted pipeline of $2,838,765 is carried by a small number of "
        "deals.\n\n**This week:** protect the largest open deals."
    )
    stub = _StubLLM(_resp(real_read))
    narrative, decision_id = await _narrate(controller, stub, monkeypatch)

    assert narrative == real_read, "a complete model read must not be discarded"
    assert "FY2026: booked" not in narrative, "must not fall back to the template"
    assert decision_id is not None
    # Enough room for a whole-book read — 500 was the bug.
    assert stub.max_tokens_seen is not None and stub.max_tokens_seen >= 1200
    # Markdown-direct: a truncated reply must still be usable prose.
    assert "JSON ONLY" not in stub.system_seen


@pytest.mark.asyncio
async def test_truncated_read_is_kept_but_flagged_never_silently_boilerplated(
    session, controller, monkeypatch
):
    """Truncation must degrade gracefully AND be recorded — not vanish."""
    partial = (
        "## FY2026 — ahead of plan\n\nBooked $1,530,000 of $1,600,000 with 55% "
        "of the year elapsed. The one thing that threatens plan is that the "
        "weighted pipeline is carried by a hand"
    )
    stub = _StubLLM(_resp(partial, stop_reason="max_tokens"))
    narrative, decision_id = await _narrate(controller, stub, monkeypatch)

    assert narrative.startswith("## FY2026"), "partial prose is still a real read"
    assert decision_id is not None
    row = (await session.execute(
        select(AgentDecision).where(AgentDecision.id == decision_id)
    )).scalar_one()
    assert row.output.get("truncated") is True, (
        "a cut-off read must be stamped truncated — the audit said it was "
        "'successful' four times while returning boilerplate"
    )


@pytest.mark.asyncio
async def test_empty_reply_falls_back_honestly_and_stamps_nothing(
    session, controller, monkeypatch
):
    """No usable text ⇒ the deterministic read, and NO decision pretending
    a model wrote it."""
    stub = _StubLLM(_resp("   "))
    narrative, decision_id = await _narrate(controller, stub, monkeypatch)

    assert "FY2026: booked" in narrative, "must be the deterministic fallback"
    assert decision_id is None, "never stamp an AgentDecision for a non-answer"
