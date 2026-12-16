"""LLM provider factory — picks the adapter from `LLM_PROVIDER` env.

D-11 closure: provider choice is now config. Default is `claude`; mock
mode is the explicit fallback for tests and dev. Adding a new provider
means dropping in a new adapter under `src/integrations/llm/` and
registering it here — no business-logic changes.

Spec: ADR-0004 LLM provider choice.
"""

from __future__ import annotations

from src.core.config import get_settings
from src.integrations.llm.base import LLMClient


def get_llm_client() -> LLMClient:
    """Return the configured LLM adapter (see `_build_llm_client`)."""
    return _build_llm_client()


def _build_llm_client() -> LLMClient:
    """Pick the adapter from configuration.

    Reads `LLM_PROVIDER` env. Recognised values:
      * `claude`        — Anthropic Claude (default)
      * `mock`          — Deterministic offline adapter; use for tests
      * `copilot`       — Microsoft Copilot Studio (TODO Phase 2b)
      * `gemini`        — Google Gemini (TODO Phase 2b)
      * `self_hosted`   — Self-hosted OSS model (TODO Phase 4+)

    Unknown values raise — better fail at boot than silently fall back.
    """
    cfg = get_settings()
    provider = cfg.LLM_PROVIDER

    if provider == "mock":
        from src.integrations.llm.mock_adapter import MockLLMClient
        return MockLLMClient()

    if provider == "claude":
        from src.integrations.llm.claude_adapter import ClaudeLLMClient
        return ClaudeLLMClient()

    if provider == "openai_compat":
        # ADR-010 — ANY OpenAI-compatible endpoint (LiteLLM proxy, OpenRouter,
        # Azure OpenAI, Groq, vLLM, Ollama…). Breadth comes from the endpoint,
        # so no provider SDK enters the pinned dependency stack.
        from src.integrations.llm.openai_compat_adapter import OpenAICompatLLMClient

        return OpenAICompatLLMClient(
            base_url=cfg.LLM_GATEWAY_BASE_URL,
            api_key=cfg.LLM_GATEWAY_API_KEY,
            model=cfg.LLM_GATEWAY_MODEL,
            embedding_model=cfg.LLM_GATEWAY_EMBEDDING_MODEL,
            timeout_s=cfg.LLM_GATEWAY_TIMEOUT_S,
        )

    # Remaining Literal values are roadmap placeholders with no adapter.
    raise ValueError(
        f"LLM_PROVIDER={provider!r} not yet supported. Set to 'claude', "
        f"'openai_compat', or 'mock'."
    )
