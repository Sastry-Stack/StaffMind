"""Microsoft Agent Framework runtime adapter (ADR-009).

THE ONLY module in the repo permitted to import ``agent_framework*``
(guardrail-linted). It projects our framework-free port onto MAF:

  * ToolSpec → ``agent_framework.tool`` FunctionTool with the EXPLICIT
    MCP-shaped JSON schema (never signature inference — the registry's
    contract is the contract).
  * RunLimits → ``FunctionInvocationConfiguration(max_iterations=…)`` so the
    loop ceiling is enforced by the runtime itself, plus per-turn
    ``max_tokens``.
  * The glass-box trace is recorded by wrapping each handler — the trace
    never depends on framework internals, so AgentDecision stamping stays
    identical across runtimes.

Anthropic Claude is the model behind MAF's first-party connector; the API
key comes from settings (same key the direct adapter uses). Construction
fails loudly without a key — this runtime must never silently no-op.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from agent_framework import Agent, FunctionInvocationConfiguration, tool
from agent_framework_anthropic import AnthropicClient

from src.agents.runtime.base import (
    AgentRunResult,
    RunLimits,
    ToolCallRecord,
    ToolSpec,
)
from src.core.config import get_settings
from src.core.exceptions import DegradedMode

_DEFAULT_MODEL = "claude-sonnet-4-6"
# Wall-clock ceiling for a whole agent run (all model turns + tool calls).
# A hung/slow provider must degrade honestly (Iron Rule 8), never hang the
# request thread forever — the MAF loop's max_iterations bounds ROUNDTRIPS but
# not wall time. Mirrors the Scribe's _SCRIBE_EXTRACTION_TIMEOUT_S precedent.
_RUN_TIMEOUT_S = 120.0

# Sampling temperature for the agent loop.
#
# Never set before, so it defaulted to the provider's 1.0 — maximum randomness
# — while every other LLM call site in this codebase pins 0.0-0.2. That is the
# wrong end of the dial for an agent graded on a strict output contract: it
# picks tools less consistently and complies with the CITES/NEXT sentinels less
# reliably, and a sentinel the model places wrongly is answer text that gets
# stripped. 0.2 matches the compose step this loop replaced.
_TEMPERATURE = 0.2


def _summarize(value: Any, limit: int = 300) -> str:
    try:
        s = json.dumps(value, default=str)
    except (TypeError, ValueError):
        s = str(value)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _has_tool_call(m: Any) -> bool:
    """True if this message carries a pending function/tool call — i.e. it is a
    tool-calling turn, not a final answer. Anthropic (via MAF) may emit text
    preamble AND a tool_use in the SAME assistant message ("Let me pull the
    data…" + call); that message is NOT the composed answer."""
    for c in getattr(m, "contents", None) or []:
        if str(getattr(c, "type", "") or "").lower() == "function_call":
            return True
    return False


def _final_answer_text(messages: list[Any]) -> str:
    """Return the model's FINAL answer — the last assistant message that is
    pure text (no pending tool call).

    MAF's ``AgentResponse.text`` concatenates EVERY message's text, so the
    model's between-tool-call narration leaks into the answer. The composed
    answer is the last assistant turn AFTER all tool calls. Critically, an
    assistant message that ALSO issued a tool call is between-tool narration,
    not a terminal answer — so it is skipped (a naive 'last assistant text'
    would surface narration and mask a ceiling-hit as success). If no terminal
    assistant text exists (loop hit a ceiling mid-tool-call), returns "" so the
    caller marks the run truncated."""
    for m in reversed(messages or []):
        role = getattr(m, "role", None)
        role_str = str(getattr(role, "value", role) or "").lower()
        if role_str != "assistant":
            continue
        if _has_tool_call(m):
            continue  # a tool-calling turn is not the final answer
        text = (getattr(m, "text", "") or "").strip()
        if text:
            return text
    return ""


def build_maf_tool(spec: ToolSpec, trace: list[ToolCallRecord]) -> Any:
    """Wrap one ToolSpec as a MAF FunctionTool that records the trace.

    The wrapper (not the framework) owns trace recording, so the glass-box
    contract holds for every runtime. Handler errors are recorded and
    re-raised as a compact message — MAF surfaces them to the model, which
    must then answer honestly with what it has (same behavior as the
    scripted runtime).
    """

    async def _invoke(**kwargs: Any) -> Any:
        turn = len(trace) + 1
        try:
            result = await spec.handler(kwargs)
        except Exception as exc:  # recorded, surfaced to the model — never swallowed
            trace.append(
                ToolCallRecord(
                    turn=turn,
                    tool=spec.name,
                    arguments=kwargs,
                    result_summary="",
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
            return {"error": f"{spec.name} failed: {type(exc).__name__}"}
        trace.append(
            ToolCallRecord(
                turn=turn,
                tool=spec.name,
                arguments=kwargs,
                result_summary=_summarize(result),
            )
        )
        return result

    return tool(
        _invoke,
        name=spec.name,
        description=spec.description,
        schema=spec.input_schema,
    )


class MafAgentRuntime:
    """AgentRuntime implementation on Microsoft Agent Framework + Claude."""

    def __init__(self, *, api_key: str | None = None, model: str | None = None) -> None:
        settings = get_settings()
        self._api_key = api_key or settings.ANTHROPIC_API_KEY
        self.model = model or _DEFAULT_MODEL
        if not self._api_key:
            raise ValueError(
                "MafAgentRuntime requires ANTHROPIC_API_KEY. "
                "Dev/CI must use LLM_PROVIDER=mock (ScriptedAgentRuntime)."
            )
        # One AnthropicClient (and its underlying httpx connection pool) is
        # reused across runs — keyed by loop-ceiling since that is baked into
        # the client's FunctionInvocationConfiguration. Constructing a fresh
        # client per turn leaked a connection pool on every request.
        self._clients: dict[int, Any] = {}

    def _client_for(self, max_turns: int) -> Any:
        # max_turns bounds MODEL roundtrips; tool iterations are one fewer (the
        # final turn must answer, not call).
        iterations = max(max_turns - 1, 1)
        client = self._clients.get(iterations)
        if client is None:
            client = AnthropicClient(
                api_key=self._api_key,
                model=self.model,
                function_invocation_configuration=FunctionInvocationConfiguration(
                    max_iterations=iterations,
                    # Cap TOTAL tool executions across all iterations — the
                    # cost/runaway backstop the loop ceiling alone doesn't give
                    # (one iteration may fan out parallel calls). Generous:
                    # ~2 calls per roundtrip.
                    max_function_calls=max(iterations * 2, 4),
                    # Abandon the tool loop after repeated tool errors instead
                    # of burning every iteration on a failing tool.
                    max_consecutive_errors_per_request=3,
                    terminate_on_unknown_calls=True,
                ),
            )
            self._clients[iterations] = client
        return client

    async def run(
        self,
        *,
        system: str,
        user_text: str,
        tools: list[ToolSpec],
        limits: RunLimits,
    ) -> AgentRunResult:
        trace: list[ToolCallRecord] = []
        maf_tools = [build_maf_tool(spec, trace) for spec in tools]

        client = self._client_for(limits.max_turns)
        agent = Agent(client, instructions=system, tools=maf_tools)
        try:
            response = await asyncio.wait_for(
                agent.run(
                    user_text,
                    options={
                        "max_tokens": limits.max_output_tokens_per_turn,
                        "temperature": _TEMPERATURE,
                    },
                ),
                timeout=_RUN_TIMEOUT_S,
            )
        except TimeoutError as exc:  # asyncio.TimeoutError is an alias (py3.11+)
            # A hung/slow provider is an honest outage (Iron Rule 8), not a
            # crash — surface as DegradedMode so the caller degrades honestly
            # (never a fabricated answer, never a hung request).
            raise DegradedMode(
                f"Agent run exceeded {_RUN_TIMEOUT_S:.0f}s wall-clock ceiling."
            ) from exc

        # The FINAL assistant message is the composed answer — NOT
        # response.text (which concatenates the model's between-tool
        # narration). See _final_answer_text.
        text = _final_answer_text(getattr(response, "messages", None) or [])
        # No terminal answer (loop hit a ceiling mid-tool-call) = honest
        # truncation, never surfaced as a completed answer.
        truncated = not text
        return AgentRunResult(
            text=text,
            tool_trace=trace,
            turns=len(trace) + (1 if text else 0),
            model=self.model,
            truncated=truncated,
        )
