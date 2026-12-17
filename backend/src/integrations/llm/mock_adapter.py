
from __future__ import annotations

import hashlib
import time
from decimal import Decimal

from src.integrations.llm.base import LLMClient, LLMResponse


class MockLLMClient(LLMClient):
    provider_name = "mock"

    async def complete(
        self,
        *,
        system: str,
        messages,
        max_tokens: int = 1024,
        temperature: float = 0.2,
        tools: list[dict] | None = None,
    ) -> LLMResponse:
        _ = tools
        t0 = time.perf_counter()
        if messages and isinstance(messages[0], dict):
            content = messages[-1].get("content", "")
        else:
            content = messages[-1].content if messages else ""
        h = hashlib.sha256((system + content).encode()).hexdigest()
        confidence = (int(h[:4], 16) / 0xFFFF)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return LLMResponse(
            content=f"[mock-llm reply h={h[:8]}] {content[:120]}",
            confidence=round(confidence, 3),
            rationale=f"Mock LLM — hash-derived confidence ({h[:8]}).",
            model="mock-1",
            provider=self.provider_name,
            input_tokens=len(content) // 4,
            output_tokens=64,
            cost_usd=Decimal("0.0000"),
            latency_ms=latency_ms,
            stop_reason="end_turn",
        )

    async def embed(self, *, text: str) -> list[float]:
        h = hashlib.sha256(text.encode()).digest()
        vec: list[float] = []
        seed = h
        while len(vec) < 1536:
            seed = hashlib.sha256(seed).digest()
            for i in range(0, len(seed), 4):
                if len(vec) >= 1536:
                    break
                n = int.from_bytes(seed[i:i+4], "big")
                vec.append((n & 0xFFFF) / 0xFFFF - 0.5)
        return vec
