"""Unit tests — provider selection + production guards (ADR-010 §5).

The bar for this work is ADDITIVE: `claude` and `mock` must behave exactly as
they did before, and production must still refuse every unsafe combination.
"""

from __future__ import annotations

import pytest

from src.core import config as core_config
from src.integrations.llm.claude_adapter import ClaudeLLMClient
from src.integrations.llm.factory import get_llm_client
from src.integrations.llm.mock_adapter import MockLLMClient
from src.integrations.llm.openai_compat_adapter import OpenAICompatLLMClient


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    core_config.get_settings.cache_clear()
    yield
    core_config.get_settings.cache_clear()


def _env(monkeypatch, **kv):
    for k, v in kv.items():
        monkeypatch.setenv(k, str(v))
    core_config.get_settings.cache_clear()


class TestProviderSelection:
    def test_mock_is_unchanged(self, monkeypatch):
        _env(monkeypatch, LLM_PROVIDER="mock")
        assert isinstance(get_llm_client(), MockLLMClient)

    def test_claude_is_unchanged(self, monkeypatch):
        _env(monkeypatch, LLM_PROVIDER="claude", ANTHROPIC_API_KEY="sk-ant-x")
        assert isinstance(get_llm_client(), ClaudeLLMClient)

    def test_openai_compat_is_selected_and_configured(self, monkeypatch):
        _env(
            monkeypatch,
            LLM_PROVIDER="openai_compat",
            LLM_GATEWAY_BASE_URL="https://gw.test/v1",
            LLM_GATEWAY_API_KEY="sk-gw",
            LLM_GATEWAY_MODEL="gpt-4o-mini",
        )
        client = get_llm_client()
        assert isinstance(client, OpenAICompatLLMClient)
        assert client.base_url == "https://gw.test/v1"
        assert client.model == "gpt-4o-mini"

    def test_a_roadmap_placeholder_still_refuses(self, monkeypatch):
        _env(monkeypatch, LLM_PROVIDER="gemini")
        with pytest.raises(ValueError, match="not yet supported"):
            get_llm_client()


class TestProductionGuards:
    """`validate_production` must keep refusing every unsafe combination."""

    def _problems(self, monkeypatch, **kv) -> list[str]:
        """The guard fires while Settings is being CONSTRUCTED, so the
        complaint arrives as a validation error out of get_settings()."""
        _env(monkeypatch, APP_ENV="production", **kv)
        try:
            core_config.get_settings()
        except Exception as exc:  # pydantic ValidationError, joined message
            return [str(exc)]
        return []

    def test_mock_still_blocked_in_production(self, monkeypatch):
        assert any("must not be 'mock'" in p
                   for p in self._problems(monkeypatch, LLM_PROVIDER="mock"))

    def test_claude_without_key_still_blocked(self, monkeypatch):
        assert any("ANTHROPIC_API_KEY is required" in p
                   for p in self._problems(monkeypatch, LLM_PROVIDER="claude",
                                           ANTHROPIC_API_KEY=""))

    def test_openai_compat_without_gateway_config_is_blocked(self, monkeypatch):
        out = self._problems(
            monkeypatch, LLM_PROVIDER="openai_compat",
            LLM_GATEWAY_BASE_URL="", LLM_GATEWAY_API_KEY="",
            ANTHROPIC_API_KEY="sk-ant-x",
        )
        assert any("LLM_GATEWAY_BASE_URL is required" in p for p in out)
        assert any("LLM_GATEWAY_API_KEY is required" in p for p in out)

    def test_openai_compat_without_anthropic_key_is_blocked(self, monkeypatch):
        """StaffMind + the Analyst still run on MAF/Anthropic (ADR-010 defers
        Layer 2) — booting without that key would break them at first use."""
        out = self._problems(
            monkeypatch, LLM_PROVIDER="openai_compat",
            LLM_GATEWAY_BASE_URL="https://gw.test/v1",
            LLM_GATEWAY_API_KEY="sk-gw", ANTHROPIC_API_KEY="",
        )
        assert any("Ask StaffMind and the Analyst" in p for p in out)

    def test_a_fully_configured_gateway_passes_the_llm_checks(self, monkeypatch):
        out = self._problems(
            monkeypatch, LLM_PROVIDER="openai_compat",
            LLM_GATEWAY_BASE_URL="https://gw.test/v1",
            LLM_GATEWAY_API_KEY="sk-gw", ANTHROPIC_API_KEY="sk-ant-x",
        )
        joined = " ".join(out)
        for fragment in ("LLM_PROVIDER", "LLM_GATEWAY", "Ask StaffMind"):
            assert fragment not in joined, f"unexpected LLM complaint: {joined}"


class TestAgentRuntimeStillServiceable:
    def test_openai_compat_keeps_the_maf_runtime_available(self, monkeypatch):
        """The 16 completion agents move to the gateway; the tool-use runtime
        must still resolve, or StaffMind breaks the moment someone asks it
        anything."""
        from src.agents.runtime.factory import reset_agent_runtime_cache

        _env(monkeypatch, LLM_PROVIDER="openai_compat",
             LLM_GATEWAY_BASE_URL="https://gw.test/v1",
             LLM_GATEWAY_API_KEY="sk-gw", ANTHROPIC_API_KEY="sk-ant-x")
        reset_agent_runtime_cache()
        try:
            from src.agents.runtime.factory import get_agent_runtime

            assert get_agent_runtime() is not None
        finally:
            reset_agent_runtime_cache()
