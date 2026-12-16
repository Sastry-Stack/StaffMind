"""Agent runtime — the ONE layer allowed to drive an LLM tool loop (ADR-009).

Ports are framework-free (`base.py`). Concrete runtimes:
  * `mock_runtime.ScriptedAgentRuntime` — deterministic, key-free; the dev/CI
    default (mirrors the LLM_PROVIDER=mock law: prod forbids it).
  * `maf_adapter` — Microsoft Agent Framework implementation (the ONLY module
    in the repo permitted to import `agent_framework`).

Everything above the port (agents, workflows, skills) sees only
`AgentRuntime` / `AgentRunResult` / `ToolSpec` — swapping runtimes is a
config change, never a refactor.
"""

from src.agents.runtime.base import (
    AgentRunResult,
    AgentRuntime,
    RunLimits,
    ToolCallRecord,
    ToolSpec,
)
from src.agents.runtime.factory import get_agent_runtime

__all__ = [
    "AgentRunResult",
    "AgentRuntime",
    "RunLimits",
    "ToolCallRecord",
    "ToolSpec",
    "get_agent_runtime",
]
