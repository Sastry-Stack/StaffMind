
from __future__ import annotations

AGENT_CLASS: dict[str, str] = {
    "AGT-05": "extraction",
    "AGT-16": "extraction",
    "AGT-02": "extraction",
    "AGT-03": "extraction",
    "AGT-13": "extraction",
    "AGT-COACH": "narration",
    "AGT-RC": "narration",
    "AGT-07": "narration",
    "AGT-11": "narration",
    "AGT-14": "narration",
    "AGT-QUOTE": "narration",
    "AGT-10": "reasoning",
    "AGT-ANALYST": "reasoning",
    "AGT-01": "reasoning",
    "AGT-04": "reasoning",
    "AGT-08": "reasoning",
    "AGT-15": "reasoning",
}

_CLASSES = frozenset({"extraction", "narration", "reasoning"})


def parse_routes(raw: str | None) -> dict[str, str]:
    routes: dict[str, str] = {}
    for segment in (raw or "").split(","):
        key, sep, value = segment.partition("=")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key and value:
            routes[key] = value
    return routes


def resolve_model(agent_id: str | None, routes: dict[str, str], default: str) -> str:
    if agent_id:
        exact = routes.get(agent_id)
        if exact:
            return exact
        bucket = AGENT_CLASS.get(agent_id)
        if bucket:
            by_class = routes.get(bucket)
            if by_class:
                return by_class
    return default


_PRICES: dict[str, tuple[float, float]] = {
    "claude-sonnet-4-6":        (0.003,   0.015),
    "claude-3-5-sonnet":        (0.003,   0.015),
    "claude-3-5-haiku":         (0.0008,  0.004),
    "claude-3-opus":            (0.015,   0.075),
    "gpt-4o":                   (0.0025,  0.010),
    "gpt-4o-mini":              (0.00015, 0.0006),
    "gpt-4.1":                  (0.002,   0.008),
    "gpt-4.1-mini":             (0.0004,  0.0016),
    "gemini-1.5-pro":           (0.00125, 0.005),
    "gemini-1.5-flash":         (0.000075, 0.0003),
    "llama-3.1-70b-instruct":   (0.0009,  0.0009),
    "llama-3.1-8b-instruct":    (0.0002,  0.0002),
}


SUPPORTED_MODELS: list[dict[str, str]] = [
    {"id": "gpt-4o-mini", "label": "GPT-4o mini", "tier": "fast",
     "provider_kind": "openai_compat",
     "note": "Cheapest sensible default for extraction."},
    {"id": "gpt-4o", "label": "GPT-4o", "tier": "strong",
     "provider_kind": "openai_compat",
     "note": "Strong general model for reasoning work."},
    {"id": "gpt-4.1-mini", "label": "GPT-4.1 mini", "tier": "fast",
     "provider_kind": "openai_compat",
     "note": "Fast, newer generation."},
    {"id": "claude-3-5-haiku", "label": "Claude 3.5 Haiku", "tier": "fast",
     "provider_kind": "openai_compat",
     "note": "Fast Anthropic model via an OpenAI-compatible gateway."},
    {"id": "claude-3-5-sonnet", "label": "Claude 3.5 Sonnet", "tier": "balanced",
     "provider_kind": "openai_compat",
     "note": "Balanced quality and cost for narration."},
    {"id": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6", "tier": "strong",
     "provider_kind": "openai_compat",
     "note": "The platform default model."},
    {"id": "gemini-1.5-flash", "label": "Gemini 1.5 Flash", "tier": "fast",
     "provider_kind": "openai_compat",
     "note": "Very cheap; good for high-volume extraction."},
    {"id": "gemini-1.5-pro", "label": "Gemini 1.5 Pro", "tier": "balanced",
     "provider_kind": "openai_compat", "note": "Google's balanced model."},
    {"id": "llama-3.1-70b-instruct", "label": "Llama 3.1 70B", "tier": "balanced",
     "provider_kind": "openai_compat",
     "note": "Open weights — self-host with vLLM or Ollama."},
]

ROUTE_CLASSES: list[dict[str, str]] = [
    {"key": "extraction", "label": "Extraction",
     "help": "Reads a meeting or record and returns structure. High volume — use a cheap model."},
    {"key": "narration", "label": "Narration",
     "help": "Writes prose over numbers already computed deterministically."},
    {"key": "reasoning", "label": "Reasoning",
     "help": "Chooses its own path across tools. Quality compounds — use a strong model."},
]


def model_price(model: str | None) -> tuple[float, float]:
    if not model:
        return (0.0, 0.0)
    name = model.strip().lower()
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    return _PRICES.get(name, (0.0, 0.0))
