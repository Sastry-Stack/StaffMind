
from __future__ import annotations

import time
from decimal import Decimal

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.integrations.llm.base import LLMClient, LLMResponse

_API = "https://api.anthropic.com/v1/messages"

_COST_PER_1K_INPUT = Decimal("0.003")
_COST_PER_1K_OUTPUT = Decimal("0.015")


class ClaudeLLMClient(LLMClient):
    provider_name = "claude"

    def __init__(
        self, *, model: str = "claude-sonnet-4-6", api_key: str | None = None
    ) -> None:
        self.model = model
        self.api_key = (api_key or "").strip() or None

    async def complete(
        self,
        *,
        system: str,
        messages,
        max_tokens: int = 1024,
        temperature: float = 0.2,
        tools: list[dict] | None = None,
    ) -> LLMResponse:
        cfg = get_settings()
        effective_key = self.api_key or cfg.ANTHROPIC_API_KEY
        if not effective_key:
            raise DegradedMode("No Anthropic API key configured.")
        body_msgs = [
            (m if isinstance(m, dict) else {"role": m.role, "content": m.content})
            for m in messages
        ]
        body: dict[str, object] = {
            "model": self.model,
            "system": system,
            "messages": body_msgs,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tools:
            body["tools"] = tools
        t0 = time.perf_counter()
        try:
            timeout = 220.0 if tools else 90.0
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    _API,
                    headers={
                        "x-api-key": effective_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json=body,
                )
        except httpx.HTTPError as exc:
            raise DegradedMode(f"Claude API call failed: {exc}") from exc
        latency_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code != 200:
            raise DegradedMode(
                f"Claude API returned {resp.status_code}.",
                details={"body": resp.text[:400]},
            )
        data = resp.json()
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage", {})
        in_tok = int(usage.get("input_tokens", 0))
        out_tok = int(usage.get("output_tokens", 0))
        cost = (
            _COST_PER_1K_INPUT * Decimal(in_tok) / 1000
            + _COST_PER_1K_OUTPUT * Decimal(out_tok) / 1000
        )
        stop = data.get("stop_reason", "")
        if stop == "end_turn" and len(text) > 64:
            confidence = 0.85
        elif stop == "max_tokens":
            confidence = 0.5
        else:
            confidence = 0.6
        return LLMResponse(
            content=text,
            confidence=confidence,
            rationale=f"Claude {self.model} stop_reason={stop}.",
            model=self.model,
            provider=self.provider_name,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
            latency_ms=latency_ms,
            stop_reason=str(stop) if stop else None,
            raw=data,
        )

    async def embed(self, *, text: str) -> list[float]:
        raise DegradedMode(
            "Claude adapter has no embedding endpoint. "
            "Configure a separate embedding provider (e.g. VOYAGE_API_KEY)."
        )
