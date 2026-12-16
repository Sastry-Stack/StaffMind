"""Unit tests — the OpenAI-compatible LLM adapter (ADR-010).

No network: a stub httpx transport answers every call. These tests pin the
normative error taxonomy in ADR-010 — EVERY failure must surface as
`DegradedMode` with a distinguishable message, never a bare exception and
never fabricated content.
"""

from __future__ import annotations

import json

import httpx
import pytest

from src.core.exceptions import DegradedMode
from src.integrations.llm.base import LLMMessage
from src.integrations.llm.openai_compat_adapter import OpenAICompatLLMClient


def _client(handler, **kw) -> OpenAICompatLLMClient:
    """An adapter wired to a stub transport (no sockets are opened)."""
    return OpenAICompatLLMClient(
        base_url=kw.pop("base_url", "https://gw.test/v1"),
        api_key=kw.pop("api_key", "sk-test"),
        model=kw.pop("model", "gpt-4o-mini"),
        transport=httpx.MockTransport(handler),
        **kw,
    )


def _ok_body(content="Hello.", finish="stop", pt=11, ct=7):
    return {
        "id": "chatcmpl-1",
        "model": "gpt-4o-mini",
        "choices": [{"index": 0, "finish_reason": finish,
                     "message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": pt, "completion_tokens": ct},
    }


async def _complete(client, **kw):
    return await client.complete(
        system=kw.pop("system", "You are a test."),
        messages=kw.pop("messages", [LLMMessage(role="user", content="hi")]),
        **kw,
    )


# ── happy path ──────────────────────────────────────────────────────────────

class TestHappyPath:
    @pytest.mark.asyncio
    async def test_maps_a_normal_reply(self):
        c = _client(lambda r: httpx.Response(200, json=_ok_body()))
        resp = await _complete(c)
        assert resp.content == "Hello."
        assert resp.provider == "openai_compat"
        assert resp.model == "gpt-4o-mini"
        assert resp.input_tokens == 11 and resp.output_tokens == 7
        assert resp.stop_reason == "end_turn"   # normalised from "stop"
        assert resp.truncated is False
        assert resp.latency_ms >= 0

    @pytest.mark.asyncio
    async def test_sends_the_openai_wire_shape(self):
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("authorization")
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_ok_body())

        c = _client(handler)
        await _complete(c, max_tokens=321, temperature=0.4)

        assert seen["url"] == "https://gw.test/v1/chat/completions"
        assert seen["auth"] == "Bearer sk-test"
        body = seen["body"]
        assert body["model"] == "gpt-4o-mini"
        assert body["max_tokens"] == 321
        assert body["temperature"] == 0.4
        # system prompt must be the first message, then the turn
        assert body["messages"][0] == {"role": "system", "content": "You are a test."}
        assert body["messages"][1] == {"role": "user", "content": "hi"}

    @pytest.mark.asyncio
    async def test_truncation_is_reported_structurally(self):
        """The Revenue Controller shipped 4 boilerplate briefs because
        truncation was invisible. It must never be invisible again."""
        c = _client(lambda r: httpx.Response(200, json=_ok_body(finish="length")))
        resp = await _complete(c)
        assert resp.stop_reason == "max_tokens"
        assert resp.truncated is True

    @pytest.mark.asyncio
    async def test_cost_is_computed_from_the_price_table(self):
        c = _client(lambda r: httpx.Response(200, json=_ok_body(pt=1000, ct=1000)))
        resp = await _complete(c)
        # gpt-4o-mini: 0.00015 in + 0.0006 out per 1K
        assert float(resp.cost_usd) == pytest.approx(0.00075, rel=1e-6)

    @pytest.mark.asyncio
    async def test_unpriced_model_reports_zero_not_a_guess(self):
        c = _client(lambda r: httpx.Response(200, json=_ok_body()), model="mystery-9")
        resp = await _complete(c)
        assert float(resp.cost_usd) == 0.0

    @pytest.mark.asyncio
    async def test_empty_content_is_returned_not_invented(self):
        """Honest-empty belongs to the caller; the adapter must not fill it."""
        c = _client(lambda r: httpx.Response(200, json=_ok_body(content="")))
        resp = await _complete(c)
        assert resp.content == ""

    @pytest.mark.asyncio
    async def test_per_call_model_override(self):
        seen: dict = {}

        def handler(request):
            seen["model"] = json.loads(request.content)["model"]
            return httpx.Response(200, json=_ok_body())

        c = _client(handler)
        await _complete(c, model="gpt-4o")
        assert seen["model"] == "gpt-4o"


# ── the error taxonomy (ADR-010, one test per row) ──────────────────────────

class TestErrorTaxonomy:
    @pytest.mark.asyncio
    async def test_missing_configuration_fails_before_any_call(self):
        c = _client(lambda r: httpx.Response(200, json=_ok_body()), base_url="")
        with pytest.raises(DegradedMode, match="not configured"):
            await _complete(c)

    @pytest.mark.asyncio
    async def test_missing_key_fails_before_any_call(self):
        c = _client(lambda r: httpx.Response(200, json=_ok_body()), api_key="")
        with pytest.raises(DegradedMode, match="not configured"):
            await _complete(c)

    @pytest.mark.asyncio
    async def test_unreachable_gateway(self):
        def boom(request):
            raise httpx.ConnectError("no route to host")

        with pytest.raises(DegradedMode, match="unreachable"):
            await _complete(_client(boom))

    @pytest.mark.asyncio
    async def test_timeout(self):
        def slow(request):
            raise httpx.ReadTimeout("too slow")

        with pytest.raises(DegradedMode, match="timed out"):
            await _complete(_client(slow))

    @pytest.mark.asyncio
    async def test_bad_credentials(self):
        c = _client(lambda r: httpx.Response(401, json={"error": {"message": "bad key"}}))
        with pytest.raises(DegradedMode, match="credentials"):
            await _complete(c)

    @pytest.mark.asyncio
    async def test_unknown_model(self):
        c = _client(lambda r: httpx.Response(
            404, json={"error": {"message": "model not found"}}))
        with pytest.raises(DegradedMode, match="not available"):
            await _complete(c)

    @pytest.mark.asyncio
    async def test_rate_limited(self):
        c = _client(lambda r: httpx.Response(429, json={"error": {"message": "slow down"}}))
        with pytest.raises(DegradedMode, match="rate-limited"):
            await _complete(c)

    @pytest.mark.asyncio
    async def test_context_length_exceeded(self):
        c = _client(lambda r: httpx.Response(400, json={"error": {
            "message": "This model's maximum context length is 8192 tokens"}}))
        with pytest.raises(DegradedMode, match="too long"):
            await _complete(c)

    @pytest.mark.asyncio
    async def test_provider_5xx(self):
        c = _client(lambda r: httpx.Response(503, text="upstream unavailable"))
        with pytest.raises(DegradedMode, match="provider error"):
            await _complete(c)

    @pytest.mark.asyncio
    async def test_unparseable_body(self):
        c = _client(lambda r: httpx.Response(200, text="<html>not json</html>"))
        with pytest.raises(DegradedMode, match="unreadable"):
            await _complete(c)

    @pytest.mark.asyncio
    async def test_valid_json_but_wrong_shape(self):
        c = _client(lambda r: httpx.Response(200, json={"unexpected": True}))
        with pytest.raises(DegradedMode, match="unreadable"):
            await _complete(c)

    @pytest.mark.asyncio
    async def test_never_leaks_the_api_key_in_an_error(self):
        c = _client(lambda r: httpx.Response(401, json={"error": {"message": "nope"}}),
                    api_key="sk-super-secret-value")
        with pytest.raises(DegradedMode) as ei:
            await _complete(c)
        assert "sk-super-secret-value" not in str(ei.value)
        assert "sk-super-secret-value" not in json.dumps(ei.value.details or {})


class TestEmbed:
    @pytest.mark.asyncio
    async def test_embed_returns_a_vector(self):
        body = {"data": [{"embedding": [0.1, 0.2, 0.3]}], "model": "text-embedding-3-small"}
        c = _client(lambda r: httpx.Response(200, json=body))
        assert await c.embed(text="hello") == [0.1, 0.2, 0.3]

    @pytest.mark.asyncio
    async def test_embed_failure_is_degraded_not_a_crash(self):
        c = _client(lambda r: httpx.Response(500, text="boom"))
        with pytest.raises(DegradedMode):
            await c.embed(text="hello")
