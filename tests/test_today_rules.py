"""Today workspace — pure priority engine (MISSION-005).

Tests the REAL rules module (src/services/today_rules). The law (005 §4):
ranking is deterministic and explainable — every item carries its score
components and a human "why"; pins are policy, not vibes; dismissed and
snoozed items are honored exactly.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.services.today_rules import (
    explain_score,
    is_active_dismissal,
    priority_score,
    rank_today,
)

NOW = datetime(2026, 7, 3, 8, 0, tzinfo=UTC)


def _item(**over):
    base = {
        "fingerprint": "risk:abc",
        "type": "coach_risk",
        "revenue_impact": 100_000,
        "urgency": 0.8,
        "evidence_strength": 0.9,
        "pinned": False,
    }
    base.update(over)
    return base


class TestScore:
    def test_score_is_deterministic(self) -> None:
        a = priority_score(_item())
        b = priority_score(_item())
        assert a == b

    def test_higher_revenue_wins_at_equal_urgency(self) -> None:
        low = priority_score(_item(revenue_impact=10_000))
        high = priority_score(_item(revenue_impact=900_000))
        assert high > low

    def test_urgency_dominates_revenue(self) -> None:
        """An overdue approval on a small deal outranks a mild risk on a
        big one — time criticality carries the largest weight."""
        urgent_small = priority_score(
            _item(urgency=1.0, revenue_impact=20_000, evidence_strength=1.0)
        )
        mild_big = priority_score(
            _item(urgency=0.3, revenue_impact=1_000_000, evidence_strength=0.9)
        )
        assert urgent_small > mild_big

    def test_zero_revenue_context_never_zeroes_the_item(self) -> None:
        s = priority_score(_item(revenue_impact=0))
        assert s > 0  # floors: no component multiplies an item away

    def test_components_bounded(self) -> None:
        s = priority_score(
            _item(revenue_impact=50_000_000, urgency=5.0, evidence_strength=9.0)
        )
        assert 0 < s <= 1.0


class TestRanking:
    def test_pinned_items_come_first_regardless_of_score(self) -> None:
        weak_pinned = _item(fingerprint="a", pinned=True, urgency=0.1, revenue_impact=0)
        strong = _item(fingerprint="b", urgency=1.0, revenue_impact=1_000_000)
        ranked = rank_today([strong, weak_pinned])
        assert ranked[0]["fingerprint"] == "a"

    def test_rest_sorted_by_score_desc(self) -> None:
        items = [
            _item(fingerprint="low", urgency=0.3),
            _item(fingerprint="high", urgency=1.0),
            _item(fingerprint="mid", urgency=0.6),
        ]
        ranked = rank_today(items)
        assert [i["fingerprint"] for i in ranked] == ["high", "mid", "low"]

    def test_dismissed_items_are_removed(self) -> None:
        items = [_item(fingerprint="keep"), _item(fingerprint="gone")]
        ranked = rank_today(items, dismissed={"gone"})
        assert [i["fingerprint"] for i in ranked] == ["keep"]

    def test_every_ranked_item_carries_score_and_why(self) -> None:
        ranked = rank_today([_item()])
        assert "priority" in ranked[0]
        assert ranked[0]["priority"]["score"] > 0
        assert ranked[0]["priority"]["components"]["urgency"] == 0.8


class TestSnooze:
    def test_snooze_active_until_expiry(self) -> None:
        assert is_active_dismissal(
            {"snoozed_until": NOW + timedelta(hours=4)}, now=NOW
        )

    def test_expired_snooze_is_inactive(self) -> None:
        assert not is_active_dismissal(
            {"snoozed_until": NOW - timedelta(minutes=1)}, now=NOW
        )

    def test_plain_dismissal_never_expires(self) -> None:
        assert is_active_dismissal({"snoozed_until": None}, now=NOW)


class TestExplain:
    def test_explanation_names_all_components(self) -> None:
        text = explain_score(_item())
        for word in ("urgency", "revenue", "evidence"):
            assert word in text.lower()
