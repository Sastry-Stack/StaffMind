"""Revenue Controller — pure reasoning rules (MISSION-006).

Tests the REAL rules module (src/services/revenue_controller_rules).
The law: every insight is a deterministic function over numbers the
Revenue Domain already computed (consumed, never re-derived); every
insight carries evidence with the actual figures plus impact, action,
expected outcome, and priority. The LLM narrates; it never computes.
"""

from __future__ import annotations

from datetime import date

from src.services.revenue_controller_rules import (
    derive_insights,
    explain_movement,
    fiscal_elapsed_fraction,
)


def _metrics(**over):
    def deal(i, w):
        return {
            "id": i,
            "name": i.upper(),
            "weighted": w,
            "close_past": False,
            "closes_late_period": False,
        }

    base = {
        "target": 1_000_000.0,
        "won_to_date": 400_000.0,
        # healthy: covers the 600k remaining gap ≥1.5x
        "weighted_pipeline": 950_000.0,
        "committed_weighted": 300_000.0,
        "elapsed_fraction": 0.5,
        "open_deals": [deal("a", 350_000.0), deal("b", 300_000.0), deal("c", 300_000.0)],
        "bookings_recent_30d": 100_000.0,
        "bookings_prior_30d": 90_000.0,
    }
    base.update(over)
    return base


class TestElapsedFraction:
    def test_mid_year_january_start(self) -> None:
        f = fiscal_elapsed_fraction(date(2026, 7, 2), fiscal_year=2026, start_month=1)
        assert 0.49 < f < 0.51

    def test_april_start_fiscal(self) -> None:
        f = fiscal_elapsed_fraction(date(2026, 4, 1), fiscal_year=2026, start_month=4)
        assert f < 0.01

    def test_clamped_to_unit_interval(self) -> None:
        assert fiscal_elapsed_fraction(date(2027, 6, 1), fiscal_year=2026, start_month=1) == 1.0
        assert fiscal_elapsed_fraction(date(2025, 6, 1), fiscal_year=2026, start_month=1) == 0.0


class TestInsights:
    def _codes(self, m):
        return {i["code"] for i in derive_insights(m)}

    def test_healthy_book_has_no_high_insights(self) -> None:
        highs = [i for i in derive_insights(_metrics()) if i["severity"] == "high"]
        assert highs == []

    def test_pace_behind_plan_flagged_with_numbers(self) -> None:
        m = _metrics(won_to_date=200_000.0, elapsed_fraction=0.6)
        insights = derive_insights(m)
        pace = next(i for i in insights if i["code"] == "behind_plan_pace")
        assert pace["severity"] == "high"
        assert any("33" in e or "20" in e for e in pace["evidence"])  # pct figures cited

    def test_coverage_gap_detected(self) -> None:
        m = _metrics(won_to_date=300_000.0, weighted_pipeline=200_000.0)
        assert "coverage_gap" in self._codes(m)

    def test_concentration_risk_top_deal_share(self) -> None:
        m = _metrics(
            weighted_pipeline=500_000.0,
            won_to_date=700_000.0,  # small gap → coverage stays quiet
            open_deals=[
                {
                    "id": "big",
                    "name": "Big",
                    "weighted": 450_000.0,
                    "close_past": False,
                    "closes_late_period": False,
                },
                {
                    "id": "s",
                    "name": "S",
                    "weighted": 50_000.0,
                    "close_past": False,
                    "closes_late_period": False,
                },
            ],
        )
        conc = next(i for i in derive_insights(m) if i["code"] == "concentration_risk")
        assert any("90" in e for e in conc["evidence"])  # 450k/500k = 90%

    def test_late_period_dependency(self) -> None:
        deals = [
            {"id": str(n), "name": str(n), "weighted": 100_000.0, "close_past": False, "closes_late_period": True}  # noqa: E501
            for n in range(3)
        ]
        m = _metrics(open_deals=deals, weighted_pipeline=300_000.0)
        assert "late_period_dependency" in self._codes(m)

    def test_stale_close_dates_share(self) -> None:
        deals = [
            {"id": "x", "name": "X", "weighted": 300_000.0, "close_past": True, "closes_late_period": False},  # noqa: E501
            {"id": "y", "name": "Y", "weighted": 200_000.0, "close_past": False, "closes_late_period": False},  # noqa: E501
        ]
        m = _metrics(open_deals=deals, weighted_pipeline=500_000.0)
        assert "close_date_hygiene" in self._codes(m)

    # (test_commit_shortfall removed with the insight itself — "commit"
    # without forecast categories was has_promise pipeline mislabeled;
    # CTO-REVIEW-V1 M-12. Returns with the RD §G.1 category schema.)
    def test_no_commit_shortfall_without_categories(self) -> None:
        m = _metrics(committed_weighted=10.0, won_to_date=300_000.0)
        assert "commit_shortfall" not in self._codes(m)

    def test_every_insight_is_complete(self) -> None:
        m = _metrics(
            won_to_date=100_000.0,
            weighted_pipeline=100_000.0,
            committed_weighted=10_000.0,
            elapsed_fraction=0.8,
        )
        for i in derive_insights(m):
            assert i["evidence"], i["code"]
            for key in ("impact", "action", "expected_outcome", "priority"):
                assert i["coaching"].get(key), (i["code"], key)


class TestMovement:
    def test_movement_attributes_won_and_pipeline_delta(self) -> None:
        prev = {
            "won_to_date": 300_000.0,
            "weighted_pipeline": 500_000.0,
            "open_deals": [
                {"id": "a", "name": "A", "weighted": 300_000.0},
                {"id": "b", "name": "B", "weighted": 200_000.0},
            ],
        }
        curr = {
            "won_to_date": 400_000.0,
            "weighted_pipeline": 350_000.0,
            "open_deals": [
                {"id": "b", "name": "B", "weighted": 350_000.0},
            ],
        }
        mv = explain_movement(prev, curr)
        assert mv["won_delta"] == 100_000.0
        assert mv["pipeline_delta"] == -150_000.0
        assert any(d["id"] == "a" for d in mv["left_pipeline"])
        assert any(d["id"] == "b" and d["delta"] == 150_000.0 for d in mv["resized"])

    def test_movement_is_symmetricly_honest_when_nothing_changed(self) -> None:
        snap = {"won_to_date": 1.0, "weighted_pipeline": 2.0, "open_deals": []}
        mv = explain_movement(snap, snap)
        assert mv["won_delta"] == 0 and mv["pipeline_delta"] == 0
        assert mv["entered_pipeline"] == [] and mv["left_pipeline"] == []
