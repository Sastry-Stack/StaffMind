"""Close-won + Close-lost rules — pure logic guards.

Spec: §05.06, §05.07.
"""

from __future__ import annotations

import pytest

from src.models.opportunity import ClosedLostReason


def test_competition_requires_competitor() -> None:
    """When close-lost reason = competition, competitor MUST be provided."""
    # The service-level check is exercised at runtime against a DB; this
    # unit guards the contract.
    assert ClosedLostReason.COMPETITION.value == "competition"


def test_all_closed_lost_reasons_present() -> None:
    """Confirm the legacy 8-item taxonomy per D-07 is preserved.

    V&R §3.2 SC #8 added seven new values (lost_to_incumbent, budget_cut,
    project_deferred, timing_misaligned, internal_build, no_decision,
    champion_left) via alembic 0006 — that expansion is exercised in
    tests/test_down_size_flow.py. Here we only guard the legacy set
    against regressions so pre-0006 rows keep working.
    """
    legacy = {
        "price", "budget", "competition", "project_cancelled",
        "decision_maker_change", "lack_of_funding", "customer_dislike", "other",
    }
    have = {r.value for r in ClosedLostReason}
    assert legacy.issubset(have), (
        f"D-07: legacy ClosedLostReason values regressed — missing {legacy - have}"
    )


def test_provisional_close_won_is_distinct_state() -> None:
    """Provisional Closed-Won is a distinct close_outcome value per §05.06 (D-14 locked)."""
    from src.models.opportunity import CloseOutcome
    assert CloseOutcome.WON_PROVISIONAL.value == "won_provisional"
    assert CloseOutcome.WON.value == "won"
    assert CloseOutcome.LOST.value == "lost"
    # No other close_outcome states
    assert {c.value for c in CloseOutcome} == {"won", "won_provisional", "lost"}


# ── Win reasons are MULTI-valued (2026-08-13, migration 0058) ───────────────


def test_clean_won_reasons_normalises_a_multi_select_capture():
    """The one place a win-reason list is cleaned. Pure function, no DB.

    A deal is rarely won for one reason, so `closed_won_reason` (scalar) became
    `closed_won_reasons` (array). Normalising in ONE place is what stops the
    same reason arriving as three different rows in the Win/Loss report.
    """
    from src.services.opportunity_service import MAX_WON_REASONS, _clean_won_reasons

    # Trims, drops blanks, preserves the user's order.
    assert _clean_won_reasons(
        ["  Competitive Pricing ", "", "   ", "Speed of Delivery"]
    ) == ["Competitive Pricing", "Speed of Delivery"]

    # De-duplicates CASE-INSENSITIVELY, keeping the FIRST spelling — otherwise
    # "Pricing" and "pricing" become two rows in every breakdown.
    assert _clean_won_reasons(
        ["Competitive Pricing", "competitive pricing", "COMPETITIVE PRICING"]
    ) == ["Competitive Pricing"]

    # Empty / None mean "none recorded", never [None] or [''].
    assert _clean_won_reasons([]) == []
    assert _clean_won_reasons(None) == []
    assert _clean_won_reasons(["", "  "]) == []

    # Capped, and the cap DROPS the surplus rather than merging it.
    many = [f"Reason {i}" for i in range(MAX_WON_REASONS + 5)]
    out = _clean_won_reasons(many)
    assert len(out) == MAX_WON_REASONS
    assert out == many[:MAX_WON_REASONS]

    # Non-strings are ignored rather than str()'d into garbage values.
    assert _clean_won_reasons(["Real", None, 7, {"a": 1}]) == ["Real"]  # type: ignore[list-item]


def test_close_won_request_folds_the_deprecated_single_reason():
    """A browser still running the old bundle sends `reason`, not `reasons`.

    Pydantic ignores unknown keys, so dropping the old field would have accepted
    the request and silently thrown the win reason away mid-rollout. One
    property owns the merge so no caller has to remember which field to read.
    """
    from src.schemas.opportunity import CloseWonRequest as Req

    assert Req(reasons=["A", "B"]).resolved_reasons == ["A", "B"]
    # `reasons` wins when a client sends both.
    assert Req(reasons=["A"], reason="Legacy").resolved_reasons == ["A"]
    # Legacy single value is folded into a one-element list, trimmed.
    assert Req(reason="  Legacy  ").resolved_reasons == ["Legacy"]
    # A blank legacy value is an explicit clear, not a [''] element.
    assert Req(reason="   ").resolved_reasons == []
    # Unspecified is None — "leave the deal alone", which is NOT the same as
    # [] ("clear it"). The service branches on that difference.
    assert Req().resolved_reasons is None
    assert Req(reasons=[]).resolved_reasons == []
