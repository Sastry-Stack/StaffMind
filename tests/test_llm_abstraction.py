"""LLM provider abstraction — D-11 closure tests.

The factory returns the right adapter; the mock adapter is deterministic;
unknown providers raise instead of silently falling back.
"""

from __future__ import annotations

import pytest

from src.core.config import Settings


def _settings(**overrides):
    base = {
        "DATABASE_URL": "postgresql+asyncpg://x/x",
        "DATABASE_URL_SYNC": "postgresql://x/x",
        "JWT_SECRET_KEY": "test_secret",
    }
    return Settings(**{**base, **overrides})  # type: ignore[call-arg]


def test_factory_returns_mock_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.integrations.llm import factory
    monkeypatch.setattr(factory, "get_settings", lambda: _settings(LLM_PROVIDER="mock"))
    client = factory.get_llm_client()
    assert client.provider_name == "mock"


def test_factory_returns_claude_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.integrations.llm import factory
    monkeypatch.setattr(factory, "get_settings", lambda: _settings(LLM_PROVIDER="claude"))
    client = factory.get_llm_client()
    assert client.provider_name == "claude"


def test_factory_refuses_unknown_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.integrations.llm import factory
    monkeypatch.setattr(factory, "get_settings", lambda: _settings(LLM_PROVIDER="copilot"))
    with pytest.raises(ValueError, match="not yet supported"):
        factory.get_llm_client()


@pytest.mark.asyncio
async def test_mock_client_complete_is_deterministic() -> None:
    from src.integrations.llm.mock_adapter import MockLLMClient
    from src.integrations.llm.base import LLMMessage
    c = MockLLMClient()
    r1 = await c.complete(
        system="sys", messages=[LLMMessage(role="user", content="hello")]
    )
    r2 = await c.complete(
        system="sys", messages=[LLMMessage(role="user", content="hello")]
    )
    assert r1.content == r2.content
    assert r1.confidence == r2.confidence
    assert 0.0 <= r1.confidence <= 1.0
    assert r1.provider == "mock"


@pytest.mark.asyncio
async def test_mock_client_embed_returns_1536d_vector() -> None:
    from src.integrations.llm.mock_adapter import MockLLMClient
    c = MockLLMClient()
    v = await c.embed(text="The quick brown fox.")
    assert len(v) == 1536
    # Values bounded in [-0.5, 0.5]
    assert all(-0.5 <= x <= 0.5 for x in v)


def test_claude_adapter_raises_degraded_mode_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Iron Rule 8: misconfiguration is DegradedMode, not RuntimeError."""
    import asyncio
    from src.integrations.llm import claude_adapter
    from src.core.exceptions import DegradedMode
    from src.integrations.llm.base import LLMMessage

    monkeypatch.setattr(claude_adapter, "get_settings",
                        lambda: _settings(ANTHROPIC_API_KEY=""))
    c = claude_adapter.ClaudeLLMClient()
    with pytest.raises(DegradedMode):
        asyncio.run(c.complete(
            system="x", messages=[LLMMessage(role="user", content="y")]
        ))
