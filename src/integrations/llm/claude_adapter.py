"""Anthropic Claude adapter. Spec: ADR-0004.

Real call against https://api.anthropic.com/v1/messages with the
configured `ANTHROPIC_API_KEY`. Iron Rule 8: failure → DegradedMode.

Confidence is synthesized from the response — Anthropic doesn't ship a
numeric score, so we map "stop_reason == end_turn" + non-trivial length
to high confidence, and partial/length-cut to low. The HITL gate consumes
this.
"""

from __future__ import annotations

import time
from decimal import Decimal

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.integrations.llm.base import LLMClient, LLMResponse

_API = "https://api.anthropic.com/v1/messages"

# Per-1k-token cost. Update when Anthropic prices change.
_COST_PER_1K_INPUT = Decimal("0.003")
_COST_PER_1K_OUTPUT = Decimal("0.015")


class ClaudeLLMClient(LLMClient):
    provider_name = "claude"

    def __init__(
        self, *, model: str = "claude-sonnet-4-6", api_key: str | None = None
    ) -> None:
        self.model = model
        #: An ORG's own key, when it supplied one. None means "use the
        #: deployment's", which is the single-tenant behaviour and remains the
        #: explicit choice an org makes by selecting the default provider.
        #:
        #: Added for AI-05: before this, an org that chose `claude` and typed
        #: in its own key was silently run on the platform's — its traffic
        #: billed to, and rate-limited with, the vendor's account.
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
        """Call the Anthropic messages endpoint.

        Optional `tools` argument enables server-side tool use — most
        notably `web_search_20250305` which lets Claude autonomously
        search the web for current information before answering. The
        agent's prompt should instruct WHEN to use the tool; Claude
        decides whether to invoke it on each call. Web search adds
        ~5-30s latency but returns real, current sources with citations.
        """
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
            # 30s was too aggressive for high-max_tokens agents (AGT-08
            # winloss with max_tokens=2500 routinely takes 40-60s end-to-end).
            # 90s gives Claude room to generate long structured outputs
            # without the adapter killing the request mid-stream.
            # 220s when web_search is enabled — each tool round-trip adds
            # 5-15s and the model may make up to `max_uses` searches;
            # AGT-01 enrichment of a real company can chain 4-5 searches
            # plus synthesis, landing at 90-120s end-to-end on a typical
            # network, so we keep generous headroom here.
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
        # Content can be a mix of:
        #   • {"type":"text", "text":"..."}
        #   • {"type":"tool_use", "name":"web_search", "input":{...}}
        #   • {"type":"web_search_tool_result", "content":[...]}
        # We only stitch together the user-facing TEXT blocks for `content`;
        # the tool_use/result blocks are kept in `raw` for debugging.
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage", {})
        in_tok = int(usage.get("input_tokens", 0))
        out_tok = int(usage.get("output_tokens", 0))
        cost = (
            _COST_PER_1K_INPUT * Decimal(in_tok) / 1000
            + _COST_PER_1K_OUTPUT * Decimal(out_tok) / 1000
        )
        # Confidence heuristic — see module docstring.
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
        # Anthropic doesn't ship an embedding endpoint as of this writing.
        # Production code should route embeddings through Voyage AI or the
        # self-hosted adapter. Phase-2a uses Voyage (separate ADR pending).
        raise DegradedMode(
            "Claude adapter has no embedding endpoint. "
            "Configure a separate embedding provider (e.g. VOYAGE_API_KEY)."
        )
