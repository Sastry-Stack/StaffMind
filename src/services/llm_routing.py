"""Per-agent model routing — ADR-010 §4.

Which model does an agent use? That is DATA, not a branch inside agent code.
This module is pure: dict in, string out. No DB, no network, no settings
import, so it is trivially testable and can never fail a live agent run.

Resolution order (first hit wins):

    1. an exact route for the agent id     e.g. "AGT-05=gpt-4o-mini"
    2. a route for the agent's CLASS       e.g. "extraction=gpt-4o-mini"
    3. the caller's default model

The three classes exist because the economics differ sharply:

    extraction  — high volume, structured output, forgiving          → cheap
    narration   — prose over numbers already computed deterministically → mid
    reasoning   — multi-step tool loops where quality compounds      → strong

Phase 2 (Settings UI) will feed the same `routes` mapping from the database
instead of config; nothing here changes when it does.
"""

from __future__ import annotations

# ── Which bucket does each rostered agent fall into? ────────────────────────
# Only agents that actually call a model appear here. Anything missing simply
# falls through to the default model, which is always safe.
AGENT_CLASS: dict[str, str] = {
    # extraction — read something, return structure
    "AGT-05": "extraction",          # Scribe: summary / commitments / tags
    "AGT-16": "extraction",          # transcript → knowledge tags
    "AGT-02": "extraction",          # Teams NL → intent
    "AGT-03": "extraction",          # MQL scoring
    "AGT-13": "extraction",          # sentiment
    # narration — the numbers are already decided; write the prose
    "AGT-COACH": "narration",
    "AGT-RC": "narration",           # Revenue Controller
    "AGT-07": "narration",           # stale-stage rationale
    "AGT-11": "narration",           # contract status
    "AGT-14": "narration",           # shortfall brief
    "AGT-QUOTE": "narration",        # proposal narrative
    # reasoning — chooses its own path; quality compounds over turns
    "AGT-10": "reasoning",           # Ask StaffMind
    "AGT-ANALYST": "reasoning",
    "AGT-01": "reasoning",           # enrichment (web search + synthesis)
    "AGT-04": "reasoning",           # call-prep brief
    "AGT-08": "reasoning",           # win/loss mining
    "AGT-15": "reasoning",           # closed-lost QBR brief
}

_CLASSES = frozenset({"extraction", "narration", "reasoning"})


def parse_routes(raw: str | None) -> dict[str, str]:
    """Parse ``"extraction=gpt-4o-mini,AGT-05=gpt-4o"`` into a mapping.

    Total by design: a malformed entry is skipped, not raised. A typo in an
    env var must never be able to take the platform down mid-run — the worst
    case is that an agent quietly uses the default model.
    """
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
    """The model this agent should use. Never raises; always returns a name."""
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


# ── Price table (USD per 1K tokens) ─────────────────────────────────────────
# Deliberately small and explicit. An unpriced model reports ZERO rather than
# a guess (Hard Rule 3): missing spend is visible and fixable; invented spend
# corrupts the budget ledger silently.
_PRICES: dict[str, tuple[float, float]] = {
    # Anthropic
    "claude-sonnet-4-6":        (0.003,   0.015),
    "claude-3-5-sonnet":        (0.003,   0.015),
    "claude-3-5-haiku":         (0.0008,  0.004),
    "claude-3-opus":            (0.015,   0.075),
    # OpenAI
    "gpt-4o":                   (0.0025,  0.010),
    "gpt-4o-mini":              (0.00015, 0.0006),
    "gpt-4.1":                  (0.002,   0.008),
    "gpt-4.1-mini":             (0.0004,  0.0016),
    # Google
    "gemini-1.5-pro":           (0.00125, 0.005),
    "gemini-1.5-flash":         (0.000075, 0.0003),
    # Meta / open weights (typical hosted rates)
    "llama-3.1-70b-instruct":   (0.0009,  0.0009),
    "llama-3.1-8b-instruct":    (0.0002,  0.0002),
}


#: The models an administrator may CHOOSE in Settings (ADR-010 Phase 2).
#: Deliberately a curated list, not free text: the platform has no behavioural
#: evals yet, so an arbitrary model could silently make every agent worse with
#: nothing to catch it. Entries are added here as they are actually tried.
SUPPORTED_MODELS: list[dict[str, str]] = [
    # id, label, tier, provider_kind, note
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

#: The routing buckets an administrator can set, in the order the UI shows
#: them. Kept beside AGENT_CLASS so the two can never drift apart.
ROUTE_CLASSES: list[dict[str, str]] = [
    {"key": "extraction", "label": "Extraction",
     "help": "Reads a meeting or record and returns structure. High volume — use a cheap model."},
    {"key": "narration", "label": "Narration",
     "help": "Writes prose over numbers already computed deterministically."},
    {"key": "reasoning", "label": "Reasoning",
     "help": "Chooses its own path across tools. Quality compounds — use a strong model."},
]


def model_price(model: str | None) -> tuple[float, float]:
    """(input_rate, output_rate) per 1K tokens; (0.0, 0.0) when unknown.

    Gateways commonly namespace models (``openai/gpt-4o-mini``,
    ``anthropic/claude-3-5-sonnet``), so the vendor prefix is stripped and the
    lookup is case-insensitive.
    """
    if not model:
        return (0.0, 0.0)
    name = model.strip().lower()
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    return _PRICES.get(name, (0.0, 0.0))
