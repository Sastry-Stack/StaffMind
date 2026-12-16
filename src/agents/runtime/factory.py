"""Runtime factory — mirrors the LLM provider factory idiom (fail at boot,
never silently fall back).

`LLM_PROVIDER` is the single provider switch for the whole AI layer (config
law: dev defaults to `mock`, production refuses `mock`). The runtime follows
the same switch so a deployment can never mix a real model with a fake loop
or vice versa.
"""

from __future__ import annotations

from src.agents.runtime.base import AgentRuntime
from src.core.config import get_settings

# The MAF runtime owns a reused AnthropicClient connection pool, so ONE
# instance is kept per process (constructed lazily). The mock runtime is
# stateless and cheap, so it is built fresh each call — this keeps the factory
# free of any test-state coupling for the dev/CI path (tests monkeypatch
# get_agent_runtime directly).
_MAF_RUNTIME: AgentRuntime | None = None


def get_agent_runtime() -> AgentRuntime:
    """Return the configured agent runtime.

    * `mock`   → ScriptedAgentRuntime (deterministic, key-free; dev/CI).
    * `claude` → Microsoft Agent Framework adapter (Anthropic connector),
      cached per process so the model client's connection pool is reused.

    Unknown values raise — better fail at boot than run ungoverned.
    """

    provider = get_settings().LLM_PROVIDER

    if provider == "mock":
        from src.agents.runtime.mock_runtime import ScriptedAgentRuntime

        return ScriptedAgentRuntime()

    # ADR-010 defers Layer 2: the tool-use runtime stays on MAF/Anthropic even
    # when the 16 completion agents are routed through an OpenAI-compatible
    # gateway. Config refuses to boot `openai_compat` in production without an
    # ANTHROPIC_API_KEY precisely so this path is always serviceable.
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
    """Drop the cached MAF runtime (test hook / config reload)."""
    global _MAF_RUNTIME
    _MAF_RUNTIME = None
