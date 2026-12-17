
from __future__ import annotations

import pytest

from src.models.opportunity import ClosedLostReason


def test_competition_requires_competitor() -> None:
    assert ClosedLostReason.COMPETITION.value == "competition"


def test_all_closed_lost_reasons_present() -> None:
    legacy = {
        "price", "budget", "competition", "project_cancelled",
        "decision_maker_change", "lack_of_funding", "customer_dislike", "other",
    }
    have = {r.value for r in ClosedLostReason}
    assert legacy.issubset(have), (
        f"D-07: legacy ClosedLostReason values regressed — missing {legacy - have}"
    )


def test_provisional_close_won_is_distinct_state() -> None:
    from src.models.opportunity import CloseOutcome
    assert CloseOutcome.WON_PROVISIONAL.value == "won_provisional"
    assert CloseOutcome.WON.value == "won"
    assert CloseOutcome.LOST.value == "lost"
    assert {c.value for c in CloseOutcome} == {"won", "won_provisional", "lost"}


def test_clean_won_reasons_normalises_a_multi_select_capture():
    from src.services.opportunity_service import MAX_WON_REASONS, _clean_won_reasons

    assert _clean_won_reasons(
        ["  Competitive Pricing ", "", "   ", "Speed of Delivery"]
    ) == ["Competitive Pricing", "Speed of Delivery"]

    assert _clean_won_reasons(
        ["Competitive Pricing", "competitive pricing", "COMPETITIVE PRICING"]
    ) == ["Competitive Pricing"]

    assert _clean_won_reasons([]) == []
    assert _clean_won_reasons(None) == []
    assert _clean_won_reasons(["", "  "]) == []

    many = [f"Reason {i}" for i in range(MAX_WON_REASONS + 5)]
    out = _clean_won_reasons(many)
    assert len(out) == MAX_WON_REASONS
    assert out == many[:MAX_WON_REASONS]

    assert _clean_won_reasons(["Real", None, 7, {"a": 1}]) == ["Real"]  # type: ignore[list-item]


def test_close_won_request_folds_the_deprecated_single_reason():
    from src.schemas.opportunity import CloseWonRequest as Req

    assert Req(reasons=["A", "B"]).resolved_reasons == ["A", "B"]
    assert Req(reasons=["A"], reason="Legacy").resolved_reasons == ["A"]
    assert Req(reason="  Legacy  ").resolved_reasons == ["Legacy"]
    assert Req(reason="   ").resolved_reasons == []
    assert Req().resolved_reasons is None
    assert Req(reasons=[]).resolved_reasons == []
