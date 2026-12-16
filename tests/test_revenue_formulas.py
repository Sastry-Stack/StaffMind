"""RD §I — the Formula Library. Pure, deterministic, Decimal-exact.

These are the ONLY definitions of weighted pipeline, gap, coverage,
attainment, and target level-selection in the codebase. Every service
consumes these; none may re-derive them (CTO-REVIEW-V1 C-1).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from src.services import revenue_formulas as rf

# ── weighted_pipeline (§I #4) ───────────────────────────────────────────


def test_weighted_pipeline_sums_amount_times_probability():
    items = [(Decimal("100000"), 50), (Decimal("40000"), 25)]
    assert rf.weighted_pipeline(items) == Decimal("60000.00")


def test_weighted_pipeline_treats_none_amounts_as_zero():
    assert rf.weighted_pipeline([(None, 90)]) == Decimal("0.00")


def test_weighted_pipeline_empty_is_zero():
    assert rf.weighted_pipeline([]) == Decimal("0.00")


# ── gap (§I #9, bookings basis) ─────────────────────────────────────────


def test_gap_is_target_minus_firm_bookings_floored_at_zero():
    assert rf.gap(Decimal("1000"), Decimal("400")) == Decimal("600")
    assert rf.gap(Decimal("1000"), Decimal("1400")) == Decimal("0")


# ── coverage (§I #8) ────────────────────────────────────────────────────


def test_coverage_is_pipeline_over_remaining_gap():
    cov = rf.coverage(
        pipeline_weighted=Decimal("900"),
        target=Decimal("1000"),
        bookings=Decimal("400"),
    )
    assert cov == Decimal("1.5")


def test_coverage_is_none_when_target_already_met():
    assert (
        rf.coverage(
            pipeline_weighted=Decimal("900"),
            target=Decimal("1000"),
            bookings=Decimal("1200"),
        )
        is None
    )


def test_coverage_is_none_without_a_target():
    assert (
        rf.coverage(
            pipeline_weighted=Decimal("900"),
            target=Decimal("0"),
            bookings=Decimal("0"),
        )
        is None
    )


# ── attainment (§I #11) ─────────────────────────────────────────────────


def test_attainment_is_bookings_over_target():
    assert rf.attainment(Decimal("250"), Decimal("1000")) == Decimal("0.25")


def test_attainment_none_without_target():
    assert rf.attainment(Decimal("250"), Decimal("0")) is None


# ── select_target_level (§F.2 — levels reconcile, NEVER sum) ────────────


class _Row:
    def __init__(self, amount, salesperson=None, region=None):
        self.target_amount = Decimal(amount)
        self.salesperson_user_id = salesperson
        self.region_id = region


def test_level_select_prefers_company_rows_and_ignores_children():
    rep = uuid.uuid4()
    region = uuid.uuid4()
    rows = [
        _Row("1000000"),                       # company plan
        _Row("600000", region=region),        # region breakdown
        _Row("300000", salesperson=rep),      # rep quota
    ]
    picked, level = rf.select_target_level(rows)
    # Company + region + rep NEVER add — the most aggregate level wins.
    assert sum(r.target_amount for r in picked) == Decimal("1000000")
    assert level == "company"


def test_level_select_falls_back_to_region_then_rep():
    region = uuid.uuid4()
    rep = uuid.uuid4()
    picked, level = rf.select_target_level(
        [_Row("600000", region=region), _Row("300000", salesperson=rep)]
    )
    assert sum(r.target_amount for r in picked) == Decimal("600000")
    assert level == "region"

    picked, level = rf.select_target_level([_Row("300000", salesperson=rep)])
    assert sum(r.target_amount for r in picked) == Decimal("300000")
    assert level == "salesperson"


def test_level_select_sums_within_one_level_only():
    # Two company-level rows (two offerings) DO add — same level.
    picked, level = rf.select_target_level([_Row("400"), _Row("600")])
    assert sum(r.target_amount for r in picked) == Decimal("1000")
    assert level == "company"


def test_level_select_empty():
    picked, level = rf.select_target_level([])
    assert picked == [] and level == "none"


def test_attainment_actual():
    assert rf.attainment_actual(Decimal("80000"), Decimal("100000")) == Decimal("0.8000")
    # no target → honest None, never 0
    assert rf.attainment_actual(Decimal("50000"), Decimal("0")) is None


def test_actuals_vs_plan_variance_signed():
    # behind plan → negative
    assert rf.actuals_vs_plan_variance(Decimal("100000"), Decimal("80000")) == Decimal("-20000.00")
    # ahead of plan → positive
    assert rf.actuals_vs_plan_variance(Decimal("100000"), Decimal("130000")) == Decimal("30000.00")


# ── rule-5 consumption guards — goal rollup (leadership-math audit #2) ────
#
# 2026-07-21: GET /reports/goal-rollup hand-rolled attainment three different
# ways (two of them folding provisional wins into the numerator — an H-8
# violation) and its by-axis variant re-derived gap as
# `target - achieved - in_pipe` (the forbidden subtract-pipeline variant,
# unfloored). These guards pin the fix: the goal-rollup family consumes the
# Formula Library and never re-derives.


def _reports_src() -> str:
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    return (repo / "src" / "routers" / "reports.py").read_text(encoding="utf-8")


def test_goal_rollup_has_no_handrolled_attainment():
    src = _reports_src()
    assert "100 * attained" not in src, (
        "rule 5: goal_rollup must call rf.attainment(), not inline float math"
    )
    assert "100 * float(achieved)" not in src, (
        "rule 5: goal-rollup by-account/by-axis must call rf.attainment()"
    )


def test_goal_rollup_attainment_is_firm_only():
    # H-8: provisional wins are a separate labeled column, NEVER inside the
    # attainment numerator.
    src = _reports_src()
    assert '+ float(rollup.get("provisional_won"' not in src, (
        "H-8: provisional_won must not inflate goal attainment"
    )


def test_goal_rollup_axis_gap_is_canonical():
    # RD §I: ONE gap formula — target minus FIRM bookings, floored at zero.
    # Subtracting pipeline was one of the five conflicting legacy variants.
    src = _reports_src()
    assert "target - achieved - in_pipe" not in src, (
        "rule 5: axis gap must be rf.gap(target, achieved) — never minus pipeline"
    )


def test_goal_rollup_family_consumes_the_library():
    # bob_cockpit already consumed rf.attainment once; the three goal-rollup
    # variants bring the total to >= 4 call sites.
    src = _reports_src()
    assert src.count("rf.attainment(") >= 4, (
        "rule 5: the goal-rollup family must route attainment through the "
        "Formula Library (goal_rollup, by-account, by-axis + bob_cockpit)"
    )
