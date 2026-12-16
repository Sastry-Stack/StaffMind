"""Agent API responses must never surface an uncalibrated confidence.

Platform rule (F-15 / H-3 / MISSION-008): "Confidence without calibration is
never displayed." The per-agent `confidence` is 3 uncalibrated stop-reason
constants (0.85/0.5/0.6), and several agent prompts also emit a
`confidence_self_assessment` into their output JSON. Ask StaffMind already zeroes
its confidence at the API boundary; the Phase-3 agent endpoints (score-mql,
enrich, call-prep, winloss, sentiment, shortfall, closed-lost, contract-status,
teams-capture) did not — they leaked both the top-level number and the
output-embedded self-assessment.

These tests lock the fix: the shared `_to_agent_response` sanitizer zeroes the
top-level confidence and strips any confidence field out of the output payload,
and every agent endpoint routes through it.
"""

from __future__ import annotations

import uuid

from src.agents.base import AgentResult
from src.routers.agents import _to_agent_response


def _fake_result(output):
    return AgentResult(
        output=output,
        decision_id=uuid.uuid4(),
        hitl_required=True,
        confidence=0.85,  # an uncalibrated stop-reason constant
        rationale="mode:test",
    )


def test_top_level_confidence_is_zeroed():
    resp = _to_agent_response(_fake_result({"mql_score": 72}))
    assert resp.confidence == 0.0, (
        "F-15/H-3: the uncalibrated stop-reason confidence must not reach the API"
    )


def test_output_embedded_self_assessment_is_stripped():
    resp = _to_agent_response(
        _fake_result({"mql_score": 72, "confidence_self_assessment": 0.9})
    )
    assert "confidence_self_assessment" not in resp.output, (
        "the LLM's self-assessed confidence must not be surfaced in the payload"
    )
    assert "confidence" not in resp.output, "no raw confidence key in the payload"
    # real content is preserved
    assert resp.output["mql_score"] == 72


def test_passthrough_fields_preserved():
    r = _fake_result({"value": "x"})
    resp = _to_agent_response(r)
    assert resp.decision_id == r.decision_id
    assert resp.rationale == "mode:test"
    assert resp.hitl_required is True


def test_non_dict_output_is_wrapped():
    resp = _to_agent_response(_fake_result("plain string"))
    assert resp.output == {"value": "plain string"}
    assert resp.confidence == 0.0


def test_no_endpoint_leaks_result_confidence():
    """Source guard: no agent endpoint may hand result.confidence straight to
    the API envelope. Every construction must go through the sanitizer (or the
    already-zeroed StaffMind path)."""
    from pathlib import Path

    src = (
        Path(__file__).resolve().parent.parent / "src" / "routers" / "agents.py"
    ).read_text(encoding="utf-8")
    assert "confidence=result.confidence" not in src, (
        "an agent endpoint still leaks the uncalibrated result.confidence — "
        "route it through _to_agent_response()"
    )
