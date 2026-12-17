
from __future__ import annotations

from src.agents.runtime.base import AgentRuntime
from src.core.config import get_settings

_MAF_RUNTIME: AgentRuntime | None = None


def get_agent_runtime() -> AgentRuntime:

    provider = get_settings().LLM_PROVIDER

    if provider == "mock":
        from src.agents.runtime.mock_runtime import ScriptedAgentRuntime

        return ScriptedAgentRuntime()

    if provider in ("claude", "openai_compat"):
        global _MAF_RUNTIME
        if _MAF_RUNTIME is None:
            from src.agents.runtime.maf_adapter import MafAgentRuntime

            _MAF_RUNTIME = MafAgentRuntime()
        return _MAF_RUNTIME

    raise ValueError(
        f"LLM_PROVIDER={provider!r} has no agent runtime. Set 'claude', "
        f"'openai_compat', or 'mock'."
    )


def reset_agent_runtime_cache() -> None:
    global _MAF_RUNTIME
    _MAF_RUNTIME = None
