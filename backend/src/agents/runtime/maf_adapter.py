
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
_RUN_TIMEOUT_S = 120.0

_TEMPERATURE = 0.2


def _summarize(value: Any, limit: int = 300) -> str:
    try:
        s = json.dumps(value, default=str)
    except (TypeError, ValueError):
        s = str(value)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _has_tool_call(m: Any) -> bool:
    for c in getattr(m, "contents", None) or []:
        if str(getattr(c, "type", "") or "").lower() == "function_call":
            return True
    return False


def _final_answer_text(messages: list[Any]) -> str:
    for m in reversed(messages or []):
        role = getattr(m, "role", None)
        role_str = str(getattr(role, "value", role) or "").lower()
        if role_str != "assistant":
            continue
        if _has_tool_call(m):
            continue
        text = (getattr(m, "text", "") or "").strip()
        if text:
            return text
    return ""


def build_maf_tool(spec: ToolSpec, trace: list[ToolCallRecord]) -> Any:

    async def _invoke(**kwargs: Any) -> Any:
        turn = len(trace) + 1
        try:
            result = await spec.handler(kwargs)
        except Exception as exc:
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

    def __init__(self, *, api_key: str | None = None, model: str | None = None) -> None:
        settings = get_settings()
        self._api_key = api_key or settings.ANTHROPIC_API_KEY
        self.model = model or _DEFAULT_MODEL
        if not self._api_key:
            raise ValueError(
                "MafAgentRuntime requires ANTHROPIC_API_KEY. "
                "Dev/CI must use LLM_PROVIDER=mock (ScriptedAgentRuntime)."
            )
        self._clients: dict[int, Any] = {}

    def _client_for(self, max_turns: int) -> Any:
        iterations = max(max_turns - 1, 1)
        client = self._clients.get(iterations)
        if client is None:
            client = AnthropicClient(
                api_key=self._api_key,
                model=self.model,
                function_invocation_configuration=FunctionInvocationConfiguration(
                    max_iterations=iterations,
                    max_function_calls=max(iterations * 2, 4),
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
        except TimeoutError as exc:
            raise DegradedMode(
                f"Agent run exceeded {_RUN_TIMEOUT_S:.0f}s wall-clock ceiling."
            ) from exc

        text = _final_answer_text(getattr(response, "messages", None) or [])
        truncated = not text
        return AgentRunResult(
            text=text,
            tool_trace=trace,
            turns=len(trace) + (1 if text else 0),
            model=self.model,
            truncated=truncated,
        )
