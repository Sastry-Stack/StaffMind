
from __future__ import annotations

import re

from src.agents.registry import REGISTRY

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

BANNED_PATTERNS: tuple[str, ...] = (
    r"\bMISSION-\d+",
    r"\bADR-\d+",
    r"\bMVP-\d+",
    r"\bRD §",
    r"\bL[0-4]\b",
    r"\bF-\d\d\b",
    r"\bH-\d+\b",
    r"0\.\.\d",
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
    for agent_id, spec in REGISTRY.items():
        bad = _offences(spec.description)
        assert not bad, f"{agent_id} description carries {bad}: {spec.description!r}"


def test_names_are_still_present_and_distinct() -> None:
    names = [s.name for s in REGISTRY.values()]
    assert all(n.strip() for n in names), "an agent has no name"
    assert len(set(names)) == len(names), "two agents share a name"
    for agent_id, spec in REGISTRY.items():
        assert len(spec.description.strip()) >= 40, (
            f"{agent_id} description is too short to be useful: {spec.description!r}"
        )


def test_the_renamed_five_kept_their_meaning() -> None:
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
