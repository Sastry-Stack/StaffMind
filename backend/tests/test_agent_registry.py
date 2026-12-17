
from __future__ import annotations

import pytest

from src.agents.registry import (
    REGISTRY,
    all_agent_ids,
    decision_id_match_set,
    resolve_agent_id,
)


def test_roster_count() -> None:
    assert len(all_agent_ids()) == 19


@pytest.mark.parametrize("decision_id,expected", [
    ("AGT-07", "AGT-07"),
    ("AGT-10", "AGT-10"),
    ("deal_coach.assess", "AGT-COACH"),
    ("scribe.draft_follow_up", "AGT-05"),
    ("revenue_controller.review", "AGT-RC"),
    ("ask_staffmind.draft_follow_up", "AGT-10"),
    ("scribe", "AGT-05"),
    ("ask_staffmind", "AGT-10"),
    ("quote.draft_narrative", "AGT-QUOTE"),
    ("platform", None),
    ("AGT-99", None),
])
def test_resolve_agent_id(decision_id: str, expected: str | None) -> None:
    assert resolve_agent_id(decision_id) == expected


def test_prefix_is_not_greedy_across_agents() -> None:
    assert resolve_agent_id("scribexyz.run") is None


def test_decision_id_match_set_specialist() -> None:
    exact, like = decision_id_match_set("AGT-COACH")
    assert "AGT-COACH" in exact and "deal_coach" in exact
    assert like == ["deal_coach"]


def test_decision_id_match_set_base_agent() -> None:
    exact, like = decision_id_match_set("AGT-01")
    assert exact == ["AGT-01"]
    assert like == []


def test_exactly_two_runtime_agents_rest_are_capabilities() -> None:
    operators = [a for a, s in REGISTRY.items() if s.kind == "operator"]
    researchers = [a for a, s in REGISTRY.items() if s.kind == "researcher"]
    agents = [a for a, s in REGISTRY.items() if s.kind in ("operator", "researcher")]
    assert operators == ["AGT-10"]
    assert researchers == ["AGT-ANALYST"]
    assert len(agents) == 2
    assert all(
        s.kind == "capability" for a, s in REGISTRY.items() if a not in agents
    )


def test_every_prefix_is_unique_to_one_agent() -> None:
    seen: dict[str, str] = {}
    for aid, spec in REGISTRY.items():
        for p in spec.decision_id_prefixes:
            assert p not in seen, f"prefix {p!r} claimed by {seen.get(p)} and {aid}"
            seen[p] = aid


def test_agent_ops_ui_labels_unenforced_thresholds_honestly() -> None:
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    src = (
        repo.parent / "frontend" / "src" / "pages" / "agent-ops" / "AgentsDirectory.tsx"
    ).read_text(encoding="utf-8")
    assert "not auto-enforced" in src, (
        "Agent Ops must label the threshold rows as recorded policy that is "
        "not auto-enforced yet (honest absence, rule 3 / F-15 spirit)."
    )
