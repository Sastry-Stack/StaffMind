
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

ToolHandler = Callable[[dict[str, Any]], Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class ToolSpec:

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    governed_write: bool = False


@dataclass(frozen=True, slots=True)
class RunLimits:

    max_turns: int = 6
    max_output_tokens_per_turn: int = 1200

    def __post_init__(self) -> None:
        if self.max_turns < 1:
            raise ValueError("max_turns must be >= 1")
        if self.max_output_tokens_per_turn < 1:
            raise ValueError("max_output_tokens_per_turn must be >= 1")


@dataclass(frozen=True, slots=True)
class ToolCallRecord:

    turn: int
    tool: str
    arguments: dict[str, Any]
    result_summary: str
    error: str | None = None


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    text: str
    tool_trace: list[ToolCallRecord] = field(default_factory=list)
    turns: int = 1
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    truncated: bool = False


class AgentRuntime(Protocol):

    async def run(
        self,
        *,
        system: str,
        user_text: str,
        tools: list[ToolSpec],
        limits: RunLimits,
    ) -> AgentRunResult:  # pragma: no cover - Protocol signature
        ...
