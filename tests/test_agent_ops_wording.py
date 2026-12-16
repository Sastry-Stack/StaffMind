"""The agent roster is described in plain language, not in sales copy.

UAT 2026-08-26 — "Review AgentOps wording/content and make it more appropriate
and less marketing-oriented."

Two things were wrong, and both were fixed at the source rather than papered
over in the UI:

  * Marketing job titles were the registry's actual `name` values — "Deal Coach
    (AI Sales Strategist)", "Revenue Controller (AI Revenue Executive)",
    "Analyst (AI Research Specialist)", "Agentic MQL Scoring" — so every surface
    reading the registry inherited them.

  * `description` is rendered VERBATIM on the Agent Ops capability cards
    (`agent_settings_service.to_dict()` -> API -> card), which meant the page
    literally displayed "ADR-009 - deep, multi-step, evidence-cited revenue
    research on the governed AgentRuntime tool-use loop." Internal reference
    codes are for whoever reads the code; they belong in comments.

This is a grep tripwire in the same spirit as the `CopilotPanel|mockResponses`
guard in CLAUDE.md: the copy is easy to reintroduce one entry at a time, and a
count that must stay at zero is what stops it. The frontend half lives in
`frontend/src/pages/agent-ops/wording.test.ts`.
"""

from __future__ import annotations

import re

from src.agents.registry import REGISTRY

#: Phrases that must never appear in text a user reads. Two kinds: the vendor
#: register ("agentic", "AI workforce") and internal provenance that means
#: nothing outside this repo ("MISSION-004", "L0", "HITL").
BANNED_SUBSTRINGS: tuple[str, ...] = (
    "AI Sales Strategist",
    "AI Revenue Executive",
    "AI Research Specialist",
    "AI workforce",
    "AI-native",
    "AI organization",
    "governed runtime",
    "specialized capabilit",
    "building blocks",
    "Agentic",
    "agentic",
    "HITL",
)

#: Internal reference schemes. Matched as patterns because the numbers vary.
BANNED_PATTERNS: tuple[str, ...] = (
    r"\bMISSION-\d+",
    r"\bADR-\d+",
    r"\bMVP-\d+",
    r"\bRD §",
    r"\bL[0-4]\b",
    r"\bF-\d\d\b",
    r"\bH-\d+\b",
    r"0\.\.\d",          # Python range notation ("0..100") in a sentence
)


def _offences(text: str) -> list[str]:
    hits = [b for b in BANNED_SUBSTRINGS if b in text]
    hits += [p for p in BANNED_PATTERNS if re.search(p, text)]
    return hits


def test_no_agent_name_carries_a_marketing_title() -> None:
    for agent_id, spec in REGISTRY.items():
        bad = _offences(spec.name)
        assert not bad, f"{agent_id} name {spec.name!r} carries {bad}"


def test_no_agent_description_carries_marketing_or_internal_codes() -> None:
    """The description is USER-FACING — it is the card's body text."""
    for agent_id, spec in REGISTRY.items():
        bad = _offences(spec.description)
        assert not bad, f"{agent_id} description carries {bad}: {spec.description!r}"


def test_names_are_still_present_and_distinct() -> None:
    """Guard the obvious way to make the tests above pass: emptying the fields."""
    names = [s.name for s in REGISTRY.values()]
    assert all(n.strip() for n in names), "an agent has no name"
    assert len(set(names)) == len(names), "two agents share a name"
    for agent_id, spec in REGISTRY.items():
        assert len(spec.description.strip()) >= 40, (
            f"{agent_id} description is too short to be useful: {spec.description!r}"
        )


def test_the_renamed_five_kept_their_meaning() -> None:
    """The rename dropped a marketing suffix; it did not change who the agent is."""
    expected = {
        "AGT-COACH": "Deal Coach",
        "AGT-RC": "Revenue Controller",
        "AGT-ANALYST": "Analyst",
        "AGT-03": "MQL Scoring",
        "AGT-10": "Ask StaffMind",
    }
    for agent_id, name in expected.items():
        assert REGISTRY[agent_id].name == name, (
            f"{agent_id} should be {name!r}, is {REGISTRY[agent_id].name!r}"
        )
