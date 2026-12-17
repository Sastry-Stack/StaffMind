
from __future__ import annotations

import pathlib
import re

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
_EMITTERS = (
    _SRC / "services" / "agent_read_tools.py",
    _SRC / "services" / "today_service.py",
    _SRC / "services" / "revenue_controller_service.py",
    _SRC / "routers" / "webhooks.py",
    _SRC / "services" / "agent_decision_service.py",
    _SRC / "services" / "ask_staffmind_service.py",
    _SRC / "services" / "autonomous_ops_rules.py",
    _SRC / "services" / "customer_workspace_service.py",
    _SRC / "services" / "mission_control_rules.py",
    _SRC / "services" / "opportunity_workspace_service.py",
    _SRC / "services" / "quote_service.py",
    _SRC / "services" / "revenue_intelligence_service.py",
    _SRC / "services" / "transcript_service.py",
    _SRC / "services" / "transcript_tag_service.py",
)
_ROUTER = _ROOT.parent / "frontend" / "src" / "lib" / "citations.ts"

NO_RECORD_BEHIND_IT = {
    "leads",
    "group",
    "formula",
    "clm_contract",
    "tag",
    "movement",
}
REFUSAL_ROWS_NEVER_SHOWN = {
    "anchor",
    "customer_workspace",
    "customer_briefing",
    "revenue_review",
    "revenue_memory",
    "revenue_intelligence",
    "meeting_recap",
    "find_records",
    "tool_scope",
    "name_match",
}
UNROUTED_BUT_SHOULD_BE = {
    "approval",
    "contract_ready",
    "mql",
    "sql",
    "ai_done",
    "customer_renewal",
    "customer_health",
    "lead_convert",
    "quote",
    "cs_handoff",
    "agent_decision",
    "research_news",
    "research_item",
}
KNOWN_NON_NAVIGABLE = NO_RECORD_BEHIND_IT | REFUSAL_ROWS_NEVER_SHOWN | UNROUTED_BUT_SHOULD_BE


_CITE_PATTERNS = (
    r'"cite":\s*f?"([a-z_]+):',
    r'"fingerprint":\s*f?"([a-z_]+):',
    r'\b\w*refs\w*"?\]?\s*(?:=|\+=)\s*\[[^\]]*?f?"([a-z_]+):',
    r'"evidence_refs":\s*\[[^\]]*?f?"([a-z_]+):',
)


def _emitted_kinds() -> set[str]:
    kinds: set[str] = set()
    for path in _EMITTERS:
        text = path.read_text(encoding="utf-8")
        for pattern in _CITE_PATTERNS:
            kinds |= set(re.findall(pattern, text, re.DOTALL))
    return kinds


def test_the_emitter_list_is_complete():
    missing = []
    for path in sorted(_SRC.rglob("*.py")):
        if path in _EMITTERS:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if re.search(r'evidence_refs.{0,80}?f?"[a-z_]+:', text, re.DOTALL) or re.search(
            r'"cite":\s*f?"[a-z_]+:', text
        ):
            missing.append(str(path.relative_to(_ROOT)).replace("\\", "/"))
    assert not missing, (
        "these files mint citations but are not scanned by this guard, so the "
        f"kinds they emit are unchecked: {missing}. Add them to _EMITTERS."
    )


def _routable_kinds() -> set[str]:
    return set(re.findall(r"case '([a-z_]+)':", _ROUTER.read_text(encoding="utf-8")))


@pytest.mark.skipif(not _ROUTER.exists(), reason="frontend not present in this checkout")
def test_every_emitted_citation_kind_is_routable_or_declared_non_navigable():
    unhandled = _emitted_kinds() - _routable_kinds() - KNOWN_NON_NAVIGABLE
    assert not unhandled, (
        f"these citation kinds are emitted but render as dead chips: {sorted(unhandled)}. "
        "Add the kind to citationHref in frontend/src/lib/citations.ts, or declare it "
        "in this file's allow-list with the reason it has no record to open."
    )


@pytest.mark.skipif(not _ROUTER.exists(), reason="frontend not present in this checkout")
def test_the_allow_list_does_not_outlive_the_gaps_it_records():
    both = KNOWN_NON_NAVIGABLE & _routable_kinds()
    assert not both, (
        f"these are routable now and should be removed from the allow-list: {sorted(both)}"
    )


@pytest.mark.skipif(not _ROUTER.exists(), reason="frontend not present in this checkout")
def test_the_allow_list_names_only_kinds_that_are_actually_emitted():
    stale = KNOWN_NON_NAVIGABLE - _emitted_kinds()
    assert not stale, (
        f"nothing emits these any more — drop them from the allow-list: {sorted(stale)}"
    )
