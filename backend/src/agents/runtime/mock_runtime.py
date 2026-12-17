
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
    try:
        s = json.dumps(value, default=str)
    except (TypeError, ValueError):
        s = str(value)
    return s if len(s) <= limit else s[: limit - 1] + "…"


class ScriptedAgentRuntime:

    model = "mock-agent-runtime"

    def __init__(self, script: list[ToolStep | FinalStep] | None = None) -> None:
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
            except Exception as exc:
                trace.append(
                    ToolCallRecord(
                        turn=turns,
                        tool=spec.name,
                        arguments=step.arguments,
                        result_summary="",
                        error=f"{type(exc).__name__}: {exc}",
                    )
                )

        return AgentRunResult(
            text="",
            tool_trace=trace,
            turns=turns,
            model=self.model,
            truncated=True,
        )
