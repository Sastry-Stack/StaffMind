"""Agent registry — decision-id attribution (Agent Ops telemetry keying).

The registry keys on AGT-codes, but embedded-service specialists log
AgentDecision rows under a dotted skill-run id ("deal_coach.assess"). These
tests lock the mapping that attributes such a decision back to its rostered
agent — without it, those agents read a permanent, false "0 runs" in Agent Ops.
"""

from __future__ import annotations

import pytest

from src.agents.registry import (
    REGISTRY,
    all_agent_ids,
    decision_id_match_set,
    resolve_agent_id,
)


def test_roster_count() -> None:
    # The headline "N specialized agents" reads registry.length; lock it so a
    # silent add/remove is caught. Gaps at 09/12 are intentional; AGT-QUOTE
    # (MVP-1 proposal drafting) is the 18th; AGT-RESEARCHER (company research) is the 19th.
    assert len(all_agent_ids()) == 19


@pytest.mark.parametrize("decision_id,expected", [
    # Base agents log under their own code (exact match).
    ("AGT-07", "AGT-07"),
    ("AGT-10", "AGT-10"),
    # Embedded specialists log a dotted skill-run id → attributed by prefix.
    ("deal_coach.assess", "AGT-COACH"),
    ("scribe.draft_follow_up", "AGT-05"),
    ("revenue_controller.review", "AGT-RC"),
    ("ask_staffmind.draft_follow_up", "AGT-10"),
    # A bare namespace (no dot) also attributes.
    ("scribe", "AGT-05"),
    ("ask_staffmind", "AGT-10"),
    ("quote.draft_narrative", "AGT-QUOTE"),  # MVP-1 proposal drafting, now rostered
    # Ids no agent claims resolve to None (rendered raw, never mis-attributed).
    ("platform", None),
    ("AGT-99", None),
])
def test_resolve_agent_id(decision_id: str, expected: str | None) -> None:
    assert resolve_agent_id(decision_id) == expected


def test_prefix_is_not_greedy_across_agents() -> None:
    # "scribe" must not swallow a hypothetical "scribex.*" — dot-boundary only.
    assert resolve_agent_id("scribexyz.run") is None


def test_decision_id_match_set_specialist() -> None:
    exact, like = decision_id_match_set("AGT-COACH")
    assert "AGT-COACH" in exact and "deal_coach" in exact
    assert like == ["deal_coach"]


def test_decision_id_match_set_base_agent() -> None:
    # A base agent matches only its own id (no prefixes).
    exact, like = decision_id_match_set("AGT-01")
    assert exact == ["AGT-01"]
    assert like == []


def test_exactly_two_runtime_agents_rest_are_capabilities() -> None:
    # ADR-009: exactly TWO entries are agents on the governed runtime —
    # Ask StaffMind (operator) + the Analyst (researcher). Everything else is a
    # specialized capability. Locks the honest split the Agent Ops UI shows.
    operators = [a for a, s in REGISTRY.items() if s.kind == "operator"]
    researchers = [a for a, s in REGISTRY.items() if s.kind == "researcher"]
    agents = [a for a, s in REGISTRY.items() if s.kind in ("operator", "researcher")]
    assert operators == ["AGT-10"]              # Ask StaffMind
    assert researchers == ["AGT-ANALYST"]       # the Analyst
    assert len(agents) == 2
    # Every other entry is a capability (never a third interactive operator).
    assert all(
        s.kind == "capability" for a, s in REGISTRY.items() if a not in agents
    )


def test_every_prefix_is_unique_to_one_agent() -> None:
    # No two agents share a decision-id prefix (else a run double-counts).
    seen: dict[str, str] = {}
    for aid, spec in REGISTRY.items():
        for p in spec.decision_id_prefixes:
            assert p not in seen, f"prefix {p!r} claimed by {seen.get(p)} and {aid}"
            seen[p] = aid


def test_agent_ops_ui_labels_unenforced_thresholds_honestly() -> None:
    """Leadership-math audit #3 (2026-07-21): the registry's numeric
    governance knobs (confidence / acceptance-rate / override-rate /
    per-call cost ceiling) are stored, admin-editable, and DISPLAYED — but
    no code path enforces them yet (the auto-demote watchdog is future
    work; only enabled + Beta/GA gate + the org budget act today).

    The honest-absence law: the Agent Ops governance card must SAY so, or
    leadership reads the numbers as live controls. This tripwire keeps the
    caption from being silently dropped."""
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    src = (
        repo / "frontend" / "src" / "pages" / "agent-ops" / "AgentsDirectory.tsx"
    ).read_text(encoding="utf-8")
    assert "not auto-enforced" in src, (
        "Agent Ops must label the threshold rows as recorded policy that is "
        "not auto-enforced yet (honest absence, rule 3 / F-15 spirit)."
    )
