"""Every citation the agents emit must be renderable by the UI that shows it.

A citation is a `kind:id` string. The backend mints them; `frontend/src/lib/
citations.ts` decides, from the `kind` prefix alone, whether the chip is a link
to the record or a dead grey pill. Nothing held the two sides together, and the
consequences were not cosmetic:

  * `assessment:` routed to /deals/<id> while carrying the ASSESSMENT row id,
    so every Deal Coach citation opened "Deal not found". That reached
    production and was found by a person clicking it, not by a test.
  * `pipeline:` is not in the routing table at all, so every revenue answer
    produced citations that could not be clicked — while the product's stated
    requirement is that answers are backed by sources the reader can follow.

This reads BOTH real sources — the Python that emits, the TypeScript that routes
— in the manner of `test_frontend_role_mirror.py`, so a new tool that invents a
citation kind fails HERE rather than shipping a chip that goes nowhere.

The allow-list below is a RECORD OF KNOWN GAPS, not an endorsement. Adding to it
should feel like a decision.
"""

from __future__ import annotations

import pathlib
import re

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
_EMITTERS = (
    _SRC / "services" / "agent_read_tools.py",
    _SRC / "services" / "today_service.py",
    # Added after a live run showed `formula:` and `snapshot:` reaching users
    # as dead chips while this guard reported clean. They are minted here and
    # travel into a turn as `evidence_refs` -> `extra_cites`, so scanning only
    # the two tool files missed them entirely. `test_the_emitter_list_is_complete`
    # below is the actual fix: it makes a new emitter file fail rather than
    # quietly widen the gap.
    _SRC / "services" / "revenue_controller_service.py",
    # ...and the ten further files the completeness check below turned up the
    # moment it was written. Every one of them had been minting citation kinds
    # nothing checked.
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
_ROUTER = _ROOT / "frontend" / "src" / "lib" / "citations.ts"

# Kinds that are deliberately NOT navigable, with the reason. Two honest
# categories and one that is simply unfinished.
NO_RECORD_BEHIND_IT = {
    # A computed answer, not a row — there is no page to open.
    #
    # `pipeline` LEFT this list in Stage 5, exactly as the review predicted
    # it would: the tool that minted it is gone, so the kind is no longer
    # emitted at all. `leads` is still here because `leads_query` survives
    # — it self-scopes a rep to their OWN leads, which the composable tools
    # cannot yet express.
    "leads",
    # A `summarize_records` bucket: "closing, 12 deals" is a number over a set,
    # and no page shows exactly that set. It stays non-navigable DELIBERATELY —
    # the alternative considered was pointing it at the first deal in the
    # bucket, which is the D28 defect with a different label. The deals behind
    # it are cited as themselves, so nothing is lost by the chip being inert.
    # (A real destination would be the grid pre-filtered to the bucket; the
    # list pages have no deep-link parameters yet — the same gap that leaves
    # `transcript:` and `task:` landing on unfiltered lists.)
    "group",
    # A provenance marker naming WHICH formula produced a number, not a row.
    # There is no page for a formula, and inventing one would be worse than
    # the grey chip.
    "formula",
    # CLM owns contracts (the domain boundary in CLAUDE.md). StaffMind stores sync
    # fields, not a contract page, so there is nothing here to open.
    "clm_contract",
    # A knowledge tag extracted from a transcript. The transcript is citable
    # and routes; the individual tag is not a record anyone can open.
    "tag",
    # Honest-absence markers ("no baseline yet").
    "movement",
}
REFUSAL_ROWS_NEVER_SHOWN = {
    # `non_evidence` rows: visible to the model so it can decline honestly,
    # never citable, so they never reach a chip at all.
    "anchor",
    "customer_workspace",
    "customer_briefing",
    "revenue_review",
    "revenue_memory",
    "revenue_intelligence",
    "meeting_recap",
    # "nothing matched" and "showing 20 of 312" — disclosures the model must
    # read and repeat, never claims it may cite.
    "find_records",
    # "these are all the deals you can see, not only yours" - the
    # population a query actually covered, said out loud so the model
    # cannot present a whole book as one person's.
    "tool_scope",
    # "I read 'Integraton' as Integration" - the declaration that a near match
    # was used. It describes the QUERY, not a record, so there is nothing for
    # it to open; and it is non-evidence, so it never reaches a chip at all.
    "name_match",
}
UNROUTED_BUT_SHOULD_BE = {
    # Today-queue fingerprints. These DO become chips on "what should I focus
    # on", and every one of them points at a real record — so each is a dead
    # link a user can see. Routing them is a known, unstarted piece of work;
    # they are listed so the count cannot grow silently.
    "approval",
    "contract_ready",
    "mql",
    "sql",
    "ai_done",
    "customer_renewal",
    "customer_health",
    "lead_convert",
    # Found 2026-09-18 when this guard was widened past the two tool files it
    # had been reading. All three point at REAL records with no page yet, so
    # each is a dead link a user can see -- listed so the count cannot grow
    # quietly again.
    #
    # `quote` deliberately does NOT route to /deals/<id>: the id in the cite is
    # the QUOTE's, not the deal's, and pointing it at the deal route is D28
    # exactly -- the defect that shipped and was found by a person clicking it.
    "quote",
    "cs_handoff",
    "agent_decision",
    # Today's news card (the fingerprint) and the item it cites. Both carry
    # the RESEARCH ITEM's id, and a brief is addressed by its record
    # (/brief/<kind>/<record id>), so there is no route an item id can name —
    # pointing it at a brief route would be D28 again. The card's own button
    # opens the brief; the chip stays a labelled pill ("News item").
    "research_news",
    "research_item",
}
KNOWN_NON_NAVIGABLE = NO_RECORD_BEHIND_IT | REFUSAL_ROWS_NEVER_SHOWN | UNROUTED_BUT_SHOULD_BE


#: Every way this codebase writes a citation id into a row or an evidence list.
#: `evidence_refs` is the one that was missing: a kind that never appears next
#: to the literal key "cite" still becomes a chip, because the accumulator
#: flattens extra_cites into the citable set.
_CITE_PATTERNS = (
    # a row's own citation
    r'"cite":\s*f?"([a-z_]+):',
    r'"fingerprint":\s*f?"([a-z_]+):',
    # any *refs list -- `evidence_refs`, `refs`, `_refs`, and the dict-literal
    # form. Keyed on the SHAPE rather than one exact variable name: the first
    # version of this looked for `evidence_refs` and missed `refs = [...]` one
    # file later, which is the same brittleness that let the gap open.
    #
    # Deliberately NOT a blanket scan for every f"word:{...}" in the file: that
    # also matches identifiers which never become citations (the consent
    # evidence ref `manual_attestation:user:<id>`, for one), and a guard that
    # cries wolf gets its allow-list padded until it means nothing.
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
    """A file that mints citations but is not scanned is a silent hole.

    This guard reported clean for weeks while `formula:` and `snapshot:` were
    rendering as dead chips, because they are minted in a service the scan did
    not read. Checking the KINDS was never enough — the list of places to look
    had to be checked too."""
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
    """A kind that becomes routable must leave the allow-list.

    Otherwise the list slowly becomes a lie: it reads as "these are known dead
    ends" while some of them have quietly been fixed, and the next person
    trusts it."""
    both = KNOWN_NON_NAVIGABLE & _routable_kinds()
    assert not both, (
        f"these are routable now and should be removed from the allow-list: {sorted(both)}"
    )


@pytest.mark.skipif(not _ROUTER.exists(), reason="frontend not present in this checkout")
def test_the_allow_list_names_only_kinds_that_are_actually_emitted():
    """A stale entry hides the fact that nothing produces that kind any more."""
    stale = KNOWN_NON_NAVIGABLE - _emitted_kinds()
    assert not stale, (
        f"nothing emits these any more — drop them from the allow-list: {sorted(stale)}"
    )
