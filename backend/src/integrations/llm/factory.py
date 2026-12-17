
from __future__ import annotations

from src.core.config import get_settings
from src.integrations.llm.base import LLMClient


def get_llm_client() -> LLMClient:
    return _build_llm_client()


def _build_llm_client() -> LLMClient:
    cfg = get_settings()
    provider = cfg.LLM_PROVIDER

    if provider == "mock":
        from src.integrations.llm.mock_adapter import MockLLMClient
        return MockLLMClient()

    if provider == "claude":
        from src.integrations.llm.claude_adapter import ClaudeLLMClient
        return ClaudeLLMClient()

    if provider == "openai_compat":
        from src.integrations.llm.openai_compat_adapter import OpenAICompatLLMClient

        return OpenAICompatLLMClient(
            base_url=cfg.LLM_GATEWAY_BASE_URL,
            api_key=cfg.LLM_GATEWAY_API_KEY,
            model=cfg.LLM_GATEWAY_MODEL,
            embedding_model=cfg.LLM_GATEWAY_EMBEDDING_MODEL,
            timeout_s=cfg.LLM_GATEWAY_TIMEOUT_S,
        )

    raise ValueError(
        f"LLM_PROVIDER={provider!r} not yet supported. Set to 'claude', "
        f"'openai_compat', or 'mock'."
    )
