"""OpenAI-compatible LLM adapter — ADR-010.

Speaks the OpenAI ``/chat/completions`` wire format over the project's
already-pinned ``httpx``. **No new dependency is introduced**: ADR-010 records
why the LiteLLM *package* was rejected (16 transitive packages and a silent
``httpx`` upgrade against a pinned stack that already carries a scar from
exactly that).

Breadth comes from the endpoint, not the import. Point ``base_url`` at:

    · a LiteLLM proxy      — 100+ providers behind one URL
    · OpenRouter           — https://openrouter.ai/api/v1
    · Azure OpenAI         — https://<res>.openai.azure.com/openai/v1
    · Groq / Together      — vendor OpenAI-compatible endpoints
    · vLLM / Ollama        — self-hosted, http://host:11434/v1
    · Anthropic            — https://api.anthropic.com/v1 (OpenAI-compat mode)

Laws honoured here:
  · Iron Rule 8 — every failure is a `DegradedMode` with a specific reason.
    No bare exception ever reaches an agent, and nothing is fabricated.
  · Hard Rule 3 — an unpriced model reports ZERO cost rather than a guess.
  · Truncation is structural (`stop_reason`/`truncated`), never buried in a
    string — the Revenue Controller shipped four boilerplate briefs because
    it was invisible (audit 2026-07-26).
"""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any

import httpx
import structlog

from src.core.exceptions import DegradedMode
from src.integrations.llm.base import LLMClient, LLMMessage, LLMResponse
from src.services.llm_routing import model_price

log = structlog.get_logger(__name__)

#: OpenAI finish_reason → our canonical stop_reason vocabulary (Anthropic's,
#: which the rest of the platform already speaks).
_FINISH_MAP = {
    "stop": "end_turn",
    "length": "max_tokens",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "content_filter": "content_filter",
}

_DEFAULT_TIMEOUT_S = 90.0


class OpenAICompatLLMClient(LLMClient):
    """Any OpenAI-compatible endpoint, behind the platform's LLMClient port."""

    provider_name = "openai_compat"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        embedding_model: str = "text-embedding-3-small",
        timeout_s: float = _DEFAULT_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self._api_key = api_key or ""
        self.model = model
        self.embedding_model = embedding_model
        self.timeout_s = timeout_s
        # Injected only by tests (httpx.MockTransport) — production leaves it
        # None so httpx builds its own connection pool.
        self._transport = transport

    # ── internals ───────────────────────────────────────────────────────────

    def _preflight(self) -> None:
        if not self.base_url or not self._api_key:
            raise DegradedMode(
                "LLM gateway is not configured.",
                details={"missing": "LLM_GATEWAY_BASE_URL or LLM_GATEWAY_API_KEY"},
            )

    @staticmethod
    def _error_text(resp: httpx.Response) -> str:
        """Best-effort provider message, never the request we sent."""
        try:
            body = resp.json()
        except Exception:
            return (resp.text or "")[:300]
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                return str(err.get("message") or "")[:300]
            if isinstance(err, str):
                return err[:300]
        return str(body)[:300]

    def _raise_for_status(self, resp: httpx.Response, model: str) -> None:
        """Map HTTP status → a specific DegradedMode (ADR-010 taxonomy)."""
        if resp.status_code < 400:
            return
        detail = self._error_text(resp)
        code = resp.status_code
        # `details` deliberately carries status + provider message only —
        # never headers, never the key.
        meta: dict[str, Any] = {"status": code, "provider_message": detail}

        if code in (401, 403):
            raise DegradedMode(
                f"LLM gateway rejected our credentials ({code}).", details=meta
            )
        if code == 404:
            raise DegradedMode(
                f"Model {model!r} is not available on this gateway.", details=meta
            )
        if code == 429:
            raise DegradedMode("LLM provider rate-limited us (429).", details=meta)
        if code == 400 and "context length" in detail.lower():
            raise DegradedMode(f"Input too long for {model!r}.", details=meta)
        if code >= 500:
            raise DegradedMode(f"LLM provider error ({code}).", details=meta)
        raise DegradedMode(f"LLM gateway refused the request ({code}).", details=meta)

    async def _post(self, path: str, payload: dict[str, Any], *, model: str) -> dict:
        self._preflight()
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_s, transport=self._transport
            ) as client:
                resp = await client.post(
                    f"{self.base_url}{path}",
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise DegradedMode(
                f"LLM gateway timed out after {self.timeout_s:.0f}s."
            ) from exc
        except httpx.HTTPError as exc:
            # Connect errors, DNS, TLS — anything transport-level.
            raise DegradedMode(f"LLM gateway unreachable: {exc}") from exc

        self._raise_for_status(resp, model)
        try:
            body = resp.json()
        except Exception as exc:
            raise DegradedMode(
                "LLM gateway returned an unreadable response."
            ) from exc
        if not isinstance(body, dict):
            raise DegradedMode("LLM gateway returned an unreadable response.")
        body["_latency_ms"] = int((time.perf_counter() - t0) * 1000)
        return body

    # ── LLMClient ───────────────────────────────────────────────────────────

    async def complete(
        self,
        *,
        system: str,
        messages: list[LLMMessage] | list[dict[str, str]],
        max_tokens: int = 1024,
        temperature: float = 0.2,
        tools: list[dict] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        use_model = model or self.model
        wire: list[dict[str, str]] = [{"role": "system", "content": system}]
        for m in messages:
            wire.append(
                m if isinstance(m, dict) else {"role": m.role, "content": m.content}
            )

        payload: dict[str, Any] = {
            "model": use_model,
            "messages": wire,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools

        body = await self._post("/chat/completions", payload, model=use_model)

        try:
            choice = (body.get("choices") or [])[0]
            message = choice.get("message") or {}
            content = message.get("content")
            if content is None:
                content = ""
            finish = str(choice.get("finish_reason") or "")
        except Exception as exc:
            raise DegradedMode(
                "LLM gateway returned an unreadable response."
            ) from exc
        if not isinstance(content, str):
            raise DegradedMode("LLM gateway returned an unreadable response.")

        usage = body.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        rate_in, rate_out = model_price(use_model)
        cost = Decimal(str(rate_in)) * Decimal(in_tok) / 1000 + Decimal(
            str(rate_out)
        ) * Decimal(out_tok) / 1000
        if rate_in == 0.0 and rate_out == 0.0 and (in_tok or out_tok):
            log.warning("llm.unpriced_model", model=use_model)

        stop_reason = _FINISH_MAP.get(finish, finish or None)
        # Mirrors the Claude adapter's heuristic so HITL gates behave the same
        # regardless of provider (Iron Rule 5 — confidence is mandatory shape).
        if stop_reason == "end_turn" and len(content) > 64:
            confidence = 0.85
        elif stop_reason == "max_tokens":
            confidence = 0.5
        else:
            confidence = 0.6

        return LLMResponse(
            content=content,
            confidence=confidence,
            rationale=(
                f"{self.provider_name} {use_model} stop_reason={stop_reason}."
            ),
            model=str(body.get("model") or use_model),
            provider=self.provider_name,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
            latency_ms=int(body.get("_latency_ms") or 0),
            stop_reason=stop_reason,
            raw=body,
        )

    async def embed(self, *, text: str) -> list[float]:
        body = await self._post(
            "/embeddings",
            {"model": self.embedding_model, "input": text},
            model=self.embedding_model,
        )
        try:
            vector = (body.get("data") or [])[0]["embedding"]
        except Exception as exc:
            raise DegradedMode(
                "LLM gateway returned an unreadable embedding."
            ) from exc
        if not isinstance(vector, list):
            raise DegradedMode("LLM gateway returned an unreadable embedding.")
        return [float(v) for v in vector]
