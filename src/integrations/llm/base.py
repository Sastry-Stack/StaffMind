"""LLM client base — provider-agnostic interface.

Every concrete adapter (Claude / Copilot / Gemini / self-hosted / mock)
implements `LLMClient`. The factory in `factory.py` picks the right
one from `LLM_PROVIDER` env.

Iron Rule 5: every response includes a `confidence` (0-1) and an
optional `rationale`. Iron Rule 8: every adapter raises DegradedMode
on failure.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: str  # "user" | "assistant"
    content: str


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """What every LLM adapter returns.

    Iron Rule 5: confidence + rationale are mandatory in shape, even if
    the provider can only synthesize an approximation. HITL gates read
    these without caring which provider produced them.
    """

    content: str
    confidence: float  # 0.0 .. 1.0
    rationale: str | None
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    latency_ms: int
    #: Why the model stopped ("end_turn", "max_tokens", "tool_use", …).
    #: Structured on purpose: it used to live only inside the `rationale`
    #: string, so callers could not tell a complete answer from a cut-off
    #: one. The Revenue Controller silently served boilerplate for four
    #: nightly reviews because of exactly that (audit 2026-07-26) — any
    #: agent asking for long prose should check `truncated`.
    stop_reason: str | None = None
    raw: dict[str, object] = field(default_factory=dict)

    @property
    def truncated(self) -> bool:
        """True when the model was cut off by the token ceiling."""
        return self.stop_reason == "max_tokens"


class LLMClient(ABC):
    """Provider-agnostic LLM facade. All adapters MUST be async."""

    provider_name: str = "abstract"

    @abstractmethod
    async def complete(
        self,
        *,
        system: str,
        messages: list[LLMMessage] | list[dict[str, str]],
        max_tokens: int = 1024,
        temperature: float = 0.2,
        tools: list[dict] | None = None,
    ) -> LLMResponse:
        ...

    @abstractmethod
    async def embed(self, *, text: str) -> list[float]:
        """Return an embedding vector. Dimensionality is per-model — see
        §06.19. Callers store the vector + the model name."""
        ...
