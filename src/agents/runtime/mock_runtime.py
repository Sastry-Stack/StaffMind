"""Scripted runtime — deterministic agent loop for dev and CI (no keys).

Mirrors the LLM_PROVIDER=mock law: development defaults to a fabricated
model, production refuses it. The script plays the MODEL's side of the loop
(which tool it "chooses", what it finally says); tool handlers are executed
FOR REAL, so tests exercise genuine scoped reads and genuine engine-intent
submissions while the model stays deterministic.

Usage in tests:
    runtime = ScriptedAgentRuntime([
        ToolStep("opportunity_lookup", {"name": "Acme"}),
        FinalStep("Acme renewal is at risk — no touch in 21 days."),
    ])
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from src.agents.runtime.base import (
    AgentRunResult,
    RunLimits,
    ToolCallRecord,
    ToolSpec,
)


@dataclass(frozen=True, slots=True)
class ToolStep:
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FinalStep:
    text: str


def _summarize(value: Any, limit: int = 300) -> str:
    """Compact JSON-safe summary for the trace (full payloads never stored)."""
    try:
        s = json.dumps(value, default=str)
    except (TypeError, ValueError):
        s = str(value)
    return s if len(s) <= limit else s[: limit - 1] + "…"


class ScriptedAgentRuntime:
    """Plays a fixed script as the model; runs real tool handlers."""

    model = "mock-agent-runtime"

    def __init__(self, script: list[ToolStep | FinalStep] | None = None) -> None:
        # No script → behave like a model that answers without tools, so any
        # accidental dev invocation degrades honestly instead of crashing.
        self._script = list(script) if script else []

    async def run(
        self,
        *,
        system: str,
        user_text: str,
        tools: list[ToolSpec],
        limits: RunLimits,
    ) -> AgentRunResult:
        by_name = {t.name: t for t in tools}
        trace: list[ToolCallRecord] = []
        turns = 0

        if not self._script:
            return AgentRunResult(
                text=f"[mock-agent] no script; echo: {user_text[:120]}",
                tool_trace=[],
                turns=1,
                model=self.model,
            )

        for step in self._script:
            if turns >= limits.max_turns:
                # Ceiling hit before the script finished — truncated-but-honest
                # partial result (never silent success).
                return AgentRunResult(
                    text="",
                    tool_trace=trace,
                    turns=turns,
                    model=self.model,
                    truncated=True,
                )
            turns += 1

            if isinstance(step, FinalStep):
                return AgentRunResult(
                    text=step.text,
                    tool_trace=trace,
                    turns=turns,
                    model=self.model,
                )

            spec = by_name.get(step.tool)
            if spec is None:
                # The scripted model asked for a tool outside the allow-list —
                # the runtime refuses (fail-closed) and records the refusal,
                # exactly what a real runtime must do with a hallucinated tool.
                trace.append(
                    ToolCallRecord(
                        turn=turns,
                        tool=step.tool,
                        arguments=step.arguments,
                        result_summary="",
                        error="tool_not_allowed",
                    )
                )
                continue
            try:
                result = await spec.handler(step.arguments)
                trace.append(
                    ToolCallRecord(
                        turn=turns,
                        tool=spec.name,
                        arguments=step.arguments,
                        result_summary=_summarize(result),
                    )
                )
            except Exception as exc:  # trace + continue — the loop decides, never swallowed
                trace.append(
                    ToolCallRecord(
                        turn=turns,
                        tool=spec.name,
                        arguments=step.arguments,
                        result_summary="",
                        error=f"{type(exc).__name__}: {exc}",
                    )
                )

        # Script exhausted without a FinalStep — honest truncation.
        return AgentRunResult(
            text="",
            tool_trace=trace,
            turns=turns,
            model=self.model,
            truncated=True,
        )
