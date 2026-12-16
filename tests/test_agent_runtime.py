"""Agent runtime port + scripted mock + MAF adapter contracts (ADR-009).

The port is the law: bounded loops, glass-box traces, fail-closed tools,
honest truncation. The scripted runtime is the dev/CI implementation
(LLM_PROVIDER=mock law); the MAF adapter is exercised at the seam we own
(tool projection, construction guards, factory wiring) — never against the
live API (that is the gated eval lane's job).
"""

from __future__ import annotations

import pytest

from src.agents.runtime.base import RunLimits, ToolSpec
from src.agents.runtime.mock_runtime import FinalStep, ScriptedAgentRuntime, ToolStep


def _echo_tool(name: str = "echo") -> ToolSpec:
    async def handler(args):
        return {"echoed": args}

    return ToolSpec(
        name=name,
        description="Echo the arguments back.",
        input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
        handler=handler,
    )


def _failing_tool() -> ToolSpec:
    async def handler(args):
        raise LookupError("no such record")

    return ToolSpec(
        name="lookup",
        description="Always fails.",
        input_schema={"type": "object", "properties": {}},
        handler=handler,
    )


# ─── ScriptedAgentRuntime: the loop contract ────────────────────────────────

async def test_final_only_script_returns_text():
    rt = ScriptedAgentRuntime([FinalStep("done")])
    res = await rt.run(system="s", user_text="u", tools=[], limits=RunLimits())
    assert res.text == "done"
    assert res.turns == 1
    assert res.tool_trace == []
    assert res.truncated is False


async def test_tool_step_runs_real_handler_and_records_trace():
    rt = ScriptedAgentRuntime([
        ToolStep("echo", {"q": "acme"}),
        FinalStep("answer built from echo"),
    ])
    res = await rt.run(system="s", user_text="u", tools=[_echo_tool()], limits=RunLimits())
    assert res.text == "answer built from echo"
    assert res.turns == 2
    assert len(res.tool_trace) == 1
    rec = res.tool_trace[0]
    assert rec.tool == "echo"
    assert rec.arguments == {"q": "acme"}
    assert "acme" in rec.result_summary
    assert rec.error is None


async def test_disallowed_tool_is_refused_and_traced():
    """A tool outside the allow-list is recorded as refused (fail-closed) and
    the run continues — mirrors how a real runtime must treat hallucinated
    tool names."""
    rt = ScriptedAgentRuntime([
        ToolStep("not_registered", {"x": 1}),
        FinalStep("recovered"),
    ])
    res = await rt.run(system="s", user_text="u", tools=[_echo_tool()], limits=RunLimits())
    assert res.text == "recovered"
    assert res.tool_trace[0].error == "tool_not_allowed"


async def test_handler_exception_is_traced_not_raised():
    rt = ScriptedAgentRuntime([
        ToolStep("lookup", {}),
        FinalStep("answered despite tool failure"),
    ])
    res = await rt.run(system="s", user_text="u", tools=[_failing_tool()], limits=RunLimits())
    assert res.text == "answered despite tool failure"
    assert "LookupError" in (res.tool_trace[0].error or "")


async def test_turn_ceiling_with_prior_work_truncates_honestly():
    rt = ScriptedAgentRuntime([
        ToolStep("echo", {"q": "1"}),
        ToolStep("echo", {"q": "2"}),
        FinalStep("never reached"),
    ])
    res = await rt.run(
        system="s", user_text="u", tools=[_echo_tool()], limits=RunLimits(max_turns=2)
    )
    assert res.truncated is True
    assert res.text == ""
    assert len(res.tool_trace) == 2


async def test_script_exhausted_without_final_is_truncated():
    rt = ScriptedAgentRuntime([ToolStep("echo", {"q": "only"})])
    res = await rt.run(system="s", user_text="u", tools=[_echo_tool()], limits=RunLimits())
    assert res.truncated is True
    assert res.tool_trace[0].tool == "echo"


async def test_empty_script_echoes_honestly():
    res = await ScriptedAgentRuntime().run(
        system="s", user_text="hello", tools=[], limits=RunLimits()
    )
    assert res.text.startswith("[mock-agent]")


def test_run_limits_validate():
    with pytest.raises(ValueError):
        RunLimits(max_turns=0)
    with pytest.raises(ValueError):
        RunLimits(max_output_tokens_per_turn=0)


# ─── Factory wiring (provider law) ──────────────────────────────────────────

async def test_factory_mock_provider_returns_scripted_runtime(monkeypatch):
    from src.core import config as core_config

    monkeypatch.setenv("LLM_PROVIDER", "mock")
    core_config.get_settings.cache_clear()
    try:
        from src.agents.runtime.factory import get_agent_runtime

        assert isinstance(get_agent_runtime(), ScriptedAgentRuntime)
    finally:
        core_config.get_settings.cache_clear()


# ─── MAF adapter: the seam we own ───────────────────────────────────────────

async def test_maf_adapter_requires_api_key(monkeypatch):
    from src.core import config as core_config

    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    core_config.get_settings.cache_clear()
    try:
        from src.agents.runtime.maf_adapter import MafAgentRuntime

        with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
            MafAgentRuntime()
    finally:
        core_config.get_settings.cache_clear()


async def test_maf_tool_projection_keeps_contract_and_traces():
    """Our ToolSpec projects onto a MAF FunctionTool with the EXPLICIT schema
    (never signature inference), and invocation records the glass-box trace."""
    from src.agents.runtime.base import ToolCallRecord
    from src.agents.runtime.maf_adapter import build_maf_tool

    spec = _echo_tool("opportunity_lookup")
    trace: list[ToolCallRecord] = []
    ft = build_maf_tool(spec, trace)

    assert ft.name == "opportunity_lookup"
    assert ft.description == "Echo the arguments back."

    result = await ft.func(q="northbridge")
    assert result == {"echoed": {"q": "northbridge"}}
    assert len(trace) == 1
    assert trace[0].tool == "opportunity_lookup"
    assert trace[0].error is None


async def test_maf_tool_projection_records_handler_errors():
    from src.agents.runtime.base import ToolCallRecord
    from src.agents.runtime.maf_adapter import build_maf_tool

    trace: list[ToolCallRecord] = []
    ft = build_maf_tool(_failing_tool(), trace)
    result = await ft.func()
    assert "failed" in str(result.get("error", ""))
    assert "LookupError" in (trace[0].error or "")


def test_maf_final_answer_drops_between_tool_narration():
    """MAF's AgentResponse.text concatenates EVERY message — the model's
    between-tool narration must NOT leak into the final answer. We take only
    the last assistant message (the composed answer)."""
    from types import SimpleNamespace

    from src.agents.runtime.maf_adapter import _final_answer_text

    msgs = [
        SimpleNamespace(role="assistant", text="Let me pull the data for you."),
        SimpleNamespace(role="tool", text=""),
        SimpleNamespace(role="assistant", text="Now let me dig deeper."),
        SimpleNamespace(role="tool", text=""),
        SimpleNamespace(role="assistant", text="## Executive summary\nThe book is healthy."),
    ]
    assert _final_answer_text(msgs) == "## Executive summary\nThe book is healthy."
    # Enum-style role objects are handled too.
    enum_role = SimpleNamespace(value="assistant")
    assert _final_answer_text(
        [SimpleNamespace(role=enum_role, text="final")]
    ) == "final"
    # Loop ended on a tool call (no assistant answer) → "" (caller truncates).
    assert _final_answer_text([SimpleNamespace(role="tool", text="")]) == ""
    assert _final_answer_text([]) == ""


def test_maf_final_answer_skips_pending_tool_call_turns():
    """HIGH-2/F6: an assistant message that ALSO issued a tool call is
    between-tool narration (a pending call), NOT a terminal answer — even when
    it is the LAST assistant message with text. A ceiling hit on a tool-calling
    turn must return "" so the caller reports truncated, never surface the
    preamble as a completed answer."""
    from types import SimpleNamespace

    from src.agents.runtime.maf_adapter import _final_answer_text

    call = SimpleNamespace(type="function_call")
    text_part = SimpleNamespace(type="text")

    # Ceiling hit on tool-calling turns, no terminal answer → "".
    truncated_msgs = [
        SimpleNamespace(role="assistant", text="Let me pull Acme.", contents=[call]),
        SimpleNamespace(role="tool", text="", contents=[]),
        SimpleNamespace(role="assistant", text="Now the forecast…", contents=[call]),
    ]
    assert _final_answer_text(truncated_msgs) == ""

    # A completed run: tool-calling turns, then a PURE-TEXT terminal answer.
    completed_msgs = [
        SimpleNamespace(role="assistant", text="Let me pull Acme.", contents=[call]),
        SimpleNamespace(role="tool", text="", contents=[]),
        SimpleNamespace(
            role="assistant",
            text="## Summary\nAcme is healthy.",
            contents=[text_part],
        ),
    ]
    assert _final_answer_text(completed_msgs) == "## Summary\nAcme is healthy."
