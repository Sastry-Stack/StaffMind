
from __future__ import annotations

import uuid

from src.agents.base import AgentResult
from src.routers.agents import _to_agent_response


def _fake_result(output):
    return AgentResult(
        output=output,
        decision_id=uuid.uuid4(),
        hitl_required=True,
        confidence=0.85,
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
    from pathlib import Path

    src = (
        Path(__file__).resolve().parent.parent / "src" / "routers" / "agents.py"
    ).read_text(encoding="utf-8")
    assert "confidence=result.confidence" not in src, (
        "an agent endpoint still leaks the uncalibrated result.confidence — "
        "route it through _to_agent_response()"
    )
