"""Runtime ports — framework-free contracts for the agent loop (ADR-009).

Design laws these types enforce:
  * Tools carry their OWN scoped handler (a closure over `(session, actor)`
    built per request) — tenancy never depends on runtime configuration.
  * Write capability exists only as tools that submit Action-Engine intents;
    a ToolSpec is marked `governed_write=True` so the registry lint can prove
    no other write path exists.
  * Loops are bounded: `RunLimits` caps turns and output tokens; a run that
    hits a ceiling returns `truncated=True` (callers surface it honestly,
    never as success).
  * Every run returns a full `tool_trace` so AgentDecision rows and OTel
    spans can show step-by-step work (glass-box law).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

# A tool handler receives the model-provided arguments (already validated
# against `input_schema` by the runtime) and returns a JSON-serializable
# result. Scoping is baked in by the caller constructing the handler as a
# closure over its tenant-scoped services.
ToolHandler = Callable[[dict[str, Any]], Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """MCP-compatible tool contract (name / description / JSON schema).

    The shape deliberately mirrors the MCP tool descriptor so a future MCP
    server is a thin projection of the same registry — no renames.
    """

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    # True only for tools whose handler submits an Action-Engine intent.
    # The registry refuses any other mutating tool (fail-closed).
    governed_write: bool = False


@dataclass(frozen=True, slots=True)
class RunLimits:
    """Per-run ceilings. Interactive callers keep turns low; background
    callers may raise them — but a ceiling always exists."""

    max_turns: int = 6
    max_output_tokens_per_turn: int = 1200

    def __post_init__(self) -> None:
        if self.max_turns < 1:
            raise ValueError("max_turns must be >= 1")
        if self.max_output_tokens_per_turn < 1:
            raise ValueError("max_output_tokens_per_turn must be >= 1")


@dataclass(frozen=True, slots=True)
class ToolCallRecord:
    """One step of the glass-box trace."""

    turn: int
    tool: str
    arguments: dict[str, Any]
    # Compact, JSON-safe summary of what came back (never the full payload —
    # traces are stored on AgentDecision rows).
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
    # True when the run ended by hitting a ceiling (turns/tokens) rather than
    # the model finishing — callers surface this honestly, never as success.
    truncated: bool = False


class AgentRuntime(Protocol):
    """The port every concrete runtime implements."""

    async def run(
        self,
        *,
        system: str,
        user_text: str,
        tools: list[ToolSpec],
        limits: RunLimits,
    ) -> AgentRunResult:  # pragma: no cover - Protocol signature
        ...
