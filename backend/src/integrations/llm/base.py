
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class LLMResponse:

    content: str
    confidence: float
    rationale: str | None
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    latency_ms: int
    stop_reason: str | None = None
    raw: dict[str, object] = field(default_factory=dict)

    @property
    def truncated(self) -> bool:
        return self.stop_reason == "max_tokens"


class LLMClient(ABC):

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
        ...
